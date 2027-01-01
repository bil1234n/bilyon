"""`WS /v1/ws/events?ticket=<one-time ticket>`: a live feed of the signed-in user's events (see publisher.py)."""
from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from apps.core.authentication import user_from_socket_ticket
from apps.core.errors import BilyonError
from apps.events.publisher import remember_loop, user_group


class UserEventsConsumer(AsyncJsonWebsocketConsumer):
    group: str | None = None

    async def connect(self) -> None:
        await self.accept()
        ticket = (parse_qs(self.scope.get("query_string", b"").decode()).get("ticket") or [""])[0]
        try:
            user = await database_sync_to_async(user_from_socket_ticket)(ticket)
        except BilyonError as exc:
            await self.send_json({"type": "error", "code": exc.code, "message": exc.message})
            await self.close(code=4403)
            return
        remember_loop(asyncio.get_running_loop())
        self.group = user_group(user.id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.send_json({"type": "hello", "user_id": str(user.id), "server_ts": int(time.time() * 1000)})

    async def receive_json(self, content: Any, **kwargs: Any) -> None:
        if isinstance(content, dict) and content.get("type") == "ping":
            await self.send_json({"type": "pong", "t": content.get("t"), "server_ts": int(time.time() * 1000)})

    async def disconnect(self, code: int) -> None:
        if self.group:
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def user_event(self, message: dict[str, Any]) -> None:
        await self.send_json(message["event"])

    async def layer_lost(self, message: dict[str, Any]) -> None:
        await self.close(code=1012)  # "service restart": the app connects again and catches up
