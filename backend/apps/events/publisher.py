"""Real-time user events.

`publish()` queues an event for delivery to every live connection of a user (group `user.<id>`). Inside a
transaction the event is sent only after COMMIT (`transaction.on_commit`), so clients never see money that a
rollback later took back. Delivery is best-effort: the REST API remains the source of truth, and clients
refetch after reconnecting.

Event envelope: {"type": "event", "event": "<name>", "data": {...}, "ts": <ms>}
  balance.updated      {account_id, kind, currency, balance}
  transaction.posted   {entry_id, kind, amount, currency, account_kind}
  request.received     {request_id, from, amount, currency, memo}
  request.updated      {request_id, status}
  security.event       {kind}
  gesture.incoming     {session_id, from, name, verified, amount, currency}   somebody is about to throw money to me
  gesture.closed       {session_id}
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from asgiref.sync import async_to_sync
from channels.layers import InMemoryChannelLayer, get_channel_layer
from django.db import transaction

log = logging.getLogger("bilyon.events")
# With Redis or Postgres any thread can send. In development (one process) messages live in that process's event loop,
# and only that loop may touch them: the first socket to connect tells us which one it is.
_loop: asyncio.AbstractEventLoop | None = None


def remember_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


def user_group(user_id: uuid.UUID | str) -> str:
    return f"user.{user_id}"


def to_group(group: str, message: dict[str, Any]) -> None:
    """Hand one message to every socket in a group, from ordinary (not async) code."""
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        if isinstance(layer, InMemoryChannelLayer) and _loop is not None and _loop.is_running():
            asyncio.run_coroutine_threadsafe(layer.group_send(group, message), _loop)
        elif hasattr(layer, "tell_group"):
            layer.tell_group(group, message)
        else:
            async_to_sync(layer.group_send)(group, message)
    except Exception:  # noqa: BLE001 - never let notifications break a payment
        log.warning("live delivery failed: %s", message.get("type"), exc_info=True)


def _send(user_id: uuid.UUID | str, name: str, data: dict[str, Any]) -> None:
    to_group(user_group(user_id), {"type": "user.event", "event": {
        "type": "event", "event": name, "data": data, "ts": int(time.time() * 1000)}})


def _deliver(user_id: uuid.UUID | str, name: str, data: dict[str, Any], notify: bool) -> None:
    _send(user_id, name, data)
    if notify:
        try:
            from apps.notifications.services import from_event

            from_event(user_id, name, data)  # inbox item (+ SMS receipt if the user opted in)
        except Exception:  # noqa: BLE001 - the inbox is best-effort, like live delivery
            log.warning("notification failed: %s", name, exc_info=True)


def publish(user_id: uuid.UUID | str | None, name: str, data: dict[str, Any], notify: bool = True) -> None:
    if user_id is None:
        return
    transaction.on_commit(lambda: _deliver(user_id, name, data, notify), robust=True)
