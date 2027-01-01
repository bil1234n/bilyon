"""WebSocket transport for gesture rooms (Django Channels).

Protocol (unchanged from the RFC):
  client -> {"type":"transition","state":S,"payload":{...}} | {"type":"resume","last_seq":n} | {"type":"ping","t":ms}
  server -> snapshot | state | peer | error | pong

Ordering guarantee: each socket receives a strictly increasing, gap-free `seq` stream. Events arrive via the
channel layer from whichever worker committed them; if one arrives ahead of a gap, the gap is backfilled from
the durable event log first, and anything already delivered is skipped.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.layers import get_channel_layer
from django.conf import settings

from apps.core.authentication import user_from_socket_ticket
from apps.core.errors import BilyonError
from apps.gestures import services
from apps.gestures.models import GestureState

log = logging.getLogger("bilyon.gestures")
_background: set[asyncio.Task[None]] = set()


def group_name(session_id: uuid.UUID | str) -> str:
    return f"gesture.{session_id}"


async def broadcast(session_id: uuid.UUID, events: list[services.Event]) -> None:
    layer = get_channel_layer()
    for ev in events:
        await layer.group_send(group_name(session_id), {"type": "gesture.event", "event": ev})
    if any(ev["state"] == GestureState.IN_FLIGHT for ev in events):
        _schedule(settings.BILYON["GESTURE_FLIGHT_TIMEOUT_SECONDS"],
                  lambda: _run_timer(services.flight_expired, session_id))


def _schedule(delay: float, fn: Callable[[], Awaitable[None]]) -> None:
    async def runner() -> None:
        await asyncio.sleep(delay + 0.05)
        try:
            await fn()
        except Exception:  # noqa: BLE001
            log.exception("gesture timer failed")

    task = asyncio.get_running_loop().create_task(runner())
    _background.add(task)  # keep a strong reference until done
    task.add_done_callback(_background.discard)


async def _run_timer(fn: Callable[..., list[services.Event]], session_id: uuid.UUID, *args: Any) -> None:
    events = await database_sync_to_async(fn)(session_id, *args)
    if events:
        await broadcast(session_id, events)


class GestureConsumer(AsyncJsonWebsocketConsumer):
    session_id: uuid.UUID
    user_id: uuid.UUID
    role: str | None = None
    joined = False
    last_sent = 0

    async def connect(self) -> None:
        await self.accept()  # accept first so a structured error can be sent before closing
        self.session_id = self.scope["url_route"]["kwargs"]["session_id"]
        qs = parse_qs(self.scope.get("query_string", b"").decode())
        ticket = (qs.get("ticket") or [""])[0]
        last_seq_raw = (qs.get("last_seq") or [None])[0]
        try:
            user = await database_sync_to_async(user_from_socket_ticket)(ticket)
            self.user_id = user.id
            # Subscribe before taking the snapshot so no event can slip between the two.
            await self.channel_layer.group_add(group_name(self.session_id), self.channel_name)
            snap, reconnected = await database_sync_to_async(services.join)(
                self.session_id, self.user_id, int(last_seq_raw) if last_seq_raw else None)
        except (BilyonError, ValueError) as exc:
            await self.channel_layer.group_discard(group_name(self.session_id), self.channel_name)
            code = getattr(exc, "code", "BAD_REQUEST")
            status = getattr(exc, "status_code", 400)
            await self.send_json({"type": "error", "code": code, "message": str(getattr(exc, "message", exc))})
            await self.close(code=4403 if status in (401, 403) else 4404)
            return
        self.joined = True
        self.role = snap["role"]
        self.last_sent = snap["seq"]
        await self.send_json(snap)
        await self.channel_layer.group_send(group_name(self.session_id), {
            "type": "gesture.peer", "origin": self.channel_name,
            "message": {"type": "peer", "event": "reconnected" if reconnected else "joined",
                        "user_id": str(self.user_id)}})

    async def receive_json(self, content: Any, **kwargs: Any) -> None:
        if not self.joined:
            return
        msg = content if isinstance(content, dict) else {}
        mtype = msg.get("type")
        try:
            if mtype == "ping":
                import time

                await self.send_json({"type": "pong", "t": msg.get("t"), "server_ts": int(time.time() * 1000)})
            elif mtype == "resume":
                snap = await database_sync_to_async(self._snapshot)(int(msg.get("last_seq", 0)))
                self.last_sent = max(self.last_sent, snap["seq"])
                await self.send_json(snap)
            elif mtype == "transition":
                payload = msg.get("payload") or {}
                if not isinstance(payload, dict):
                    raise services.GestureError("payload must be an object", code="GESTURE_BAD_MESSAGE")
                events, err = await database_sync_to_async(services.transition)(
                    self.session_id, self.user_id, str(msg.get("state", "")), payload)
                await broadcast(self.session_id, events)
                if err:
                    raise err
            else:
                raise services.GestureError(f"Unknown message type {mtype!r}", code="GESTURE_BAD_MESSAGE")
        except BilyonError as exc:
            await self.send_json({"type": "error", "code": exc.code, "message": exc.message})

    def _snapshot(self, last_seq: int) -> services.Event:
        from apps.gestures.models import GestureSession

        return services.snapshot(GestureSession.objects.get(id=self.session_id), self.user_id, last_seq)

    async def disconnect(self, code: int) -> None:
        if not self.joined:
            return
        await self.channel_layer.group_discard(group_name(self.session_id), self.channel_name)
        start_grace = await database_sync_to_async(services.leave)(self.session_id, self.user_id)
        if start_grace:
            grace = settings.BILYON["GESTURE_RECONNECT_GRACE_SECONDS"]
            await self.channel_layer.group_send(group_name(self.session_id), {
                "type": "gesture.peer", "origin": self.channel_name,
                "message": {"type": "peer", "event": "disconnected", "user_id": str(self.user_id),
                            "grace_seconds": grace}})
            sid, uid = self.session_id, self.user_id
            _schedule(grace, lambda: _run_timer(services.grace_expired, sid, uid))

    # ---- channel-layer handlers --------------------------------------------------------------------
    async def gesture_event(self, message: dict[str, Any]) -> None:
        ev = message["event"]
        seq = int(ev["seq"])
        if seq <= self.last_sent:
            return
        if seq > self.last_sent + 1:
            for missing in await database_sync_to_async(services.events_between)(self.session_id, self.last_sent,
                                                                                 seq - 1):
                await self.send_json(services.seen_by(missing, self.role))
        await self.send_json(services.seen_by(ev, self.role))
        self.last_sent = seq

    async def gesture_peer(self, message: dict[str, Any]) -> None:
        if message.get("origin") != self.channel_name:
            await self.send_json(message["message"])

    async def layer_lost(self, message: dict[str, Any]) -> None:
        await self.close(code=1012)  # "service restart": the phone connects again and resumes where it was
