"""Live messages between copies of the server through PostgreSQL (LISTEN / NOTIFY), for running without Redis.

Two people who touch phones, or a shop and its customer, can be connected to different copies of the server. Each copy
keeps one direct connection to the database and listens there for the groups of the people connected to it. Sending to a
group is one NOTIFY, which reaches every copy that listens.

A notification nobody heard is gone, so this never pretends: when the listening connection breaks, everybody connected
here is asked to connect again (`layer_lost`), and the apps then catch up from the database as after any network drop.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import uuid
from typing import Any
from weakref import WeakKeyDictionary

import psycopg
from channels.exceptions import ChannelFull
from channels.layers import BaseChannelLayer
from django.conf import settings
from django.db import connections

from apps.core import pgshared

log = logging.getLogger("bilyon.live")
LOST = {"type": "layer.lost"}
LONGEST = 7_500  # bytes; PostgreSQL's own limit for a notification is 8,000
CHECK_SECONDS = 45  # finds a dead connection, and keeps a database that goes to sleep (Neon) awake while people are on


def _topic(name: str) -> str:
    return "bl_" + hashlib.sha256(name.encode()).hexdigest()[:40]  # names may be longer than PostgreSQL allows


class _Ear:
    """The listening side, for one event loop (a server has one; every test has its own)."""

    def __init__(self, capacity: int) -> None:
        self.loop = asyncio.get_running_loop()
        self.capacity = capacity
        self.queues: dict[str, asyncio.Queue[dict[str, Any]]] = {}
        self.members: dict[str, set[str]] = {}  # topic -> the channels here that want its messages
        self.conn: psycopg.AsyncConnection[Any] | None = None
        self.fd = -1
        self.busy = asyncio.Lock()  # one command at a time on the connection
        self.keeper: asyncio.Task[None] | None = None
        self.tasks: set[asyncio.Task[None]] = set()

    def _start(self, work: Any) -> asyncio.Task[None]:
        task = self.loop.create_task(work)
        self.tasks.add(task)  # a task nobody holds on to can be thrown away half-way
        task.add_done_callback(self.tasks.discard)
        return task

    # --- who wants what
    def queue(self, channel: str) -> asyncio.Queue[dict[str, Any]]:
        return self.queues.setdefault(channel, asyncio.Queue(self.capacity))

    async def join(self, topic: str, channel: str) -> None:
        """Returns only when the database has us on its list: whatever is sent after this arrives."""
        try:
            await asyncio.shield(self._start(self._join(topic, channel)))
        except asyncio.CancelledError:  # the phone hung up half-way. The command finishes by itself; then tidy up
            self._start(self.leave(topic, channel))
            raise

    async def _join(self, topic: str, channel: str) -> None:
        async with self.busy:
            if self.conn is None:
                await self._connect()
            if topic not in self.members:
                await self._do(f'LISTEN "{topic}"')
            self.members.setdefault(topic, set()).add(channel)

    async def leave(self, topic: str, channel: str) -> None:
        async with self.busy:
            here = self.members.get(topic)
            if here is None:
                return
            here.discard(channel)
            if not here:
                del self.members[topic]
                if self.conn is not None:
                    with contextlib.suppress(psycopg.Error):
                        await self._do(f'UNLISTEN "{topic}"')

    # --- the connection
    async def _connect(self) -> None:
        where = settings.DIRECT_DATABASE or connections["default"].settings_dict
        conn = await psycopg.AsyncConnection.connect(**{"connect_timeout": 10, **pgshared.address(where)})
        conn.add_notify_handler(self._heard)
        self.conn, self.fd, self.members = conn, conn.fileno(), {}
        self.loop.add_reader(self.fd, self._readable)
        self.keeper = self._start(self._keep(conn))

    async def _do(self, sql: str) -> None:
        conn = self.conn
        if conn is None:
            raise psycopg.OperationalError("the listening connection is gone")
        self.loop.remove_reader(self.fd)  # the driver watches the socket itself while a command runs
        try:
            await asyncio.wait_for(conn.execute(sql), 10)  # type: ignore[arg-type]
        except (psycopg.Error, TimeoutError) as exc:
            self._lost(exc)
            raise psycopg.OperationalError("the listening connection broke") from exc
        self.loop.add_reader(self.fd, self._readable)
        self._readable()  # something may have come in behind the answer

    def _readable(self) -> None:
        if self.conn is None:
            return
        pg = self.conn.pgconn
        try:
            for _ in range(2):  # TLS can hold back a second piece that the socket no longer announces
                pg.consume_input()
                while note := pg.notifies():
                    if pg.notify_handler:
                        pg.notify_handler(note)
        except psycopg.Error as exc:
            self._lost(exc)

    def _lost(self, why: BaseException) -> None:
        conn, self.conn = self.conn, None
        if conn is None:
            return
        log.warning("live messages: the database connection ended (%s). Everyone here will connect again.",
                    str(why).strip().splitlines()[0] if str(why) else type(why).__name__)
        self.loop.remove_reader(self.fd)
        conn.pgconn.finish()
        everyone = set().union(*self.members.values()) if self.members else set()
        self.members = {}
        for channel in everyone:
            self._put(channel, LOST)

    async def _keep(self, conn: psycopg.AsyncConnection[Any]) -> None:
        while True:
            await asyncio.sleep(CHECK_SECONDS)
            async with self.busy:
                if self.conn is not conn:
                    return
                if not self.members:  # nobody here any more: let the database sleep
                    await self._hang_up()
                    return
                with contextlib.suppress(psycopg.Error):
                    await self._do("SELECT 1")

    async def _hang_up(self) -> None:
        conn, self.conn, self.members = self.conn, None, {}
        if conn is not None:
            self.loop.remove_reader(self.fd)
            await conn.close()

    async def close(self) -> None:
        if self.keeper is not None:
            self.keeper.cancel()
        async with self.busy:
            await self._hang_up()

    # --- messages
    def _heard(self, note: psycopg.Notify) -> None:
        if not self.members.get(note.channel):
            return
        body = json.loads(note.payload)
        if "ref" in body:  # too long for a notification: it waits in the table
            self._start(self._fetch(note.channel, body["ref"]))
        else:
            self._hand_out(note.channel, note.payload)

    async def _fetch(self, topic: str, key: str) -> None:
        rows = await asyncio.to_thread(pgshared.run, "SELECT value::text FROM shared_values WHERE key = %s", key)
        if rows:
            self._hand_out(topic, rows[0][0])

    def _hand_out(self, topic: str, payload: str) -> None:
        for channel in list(self.members.get(topic, ())):
            body = json.loads(payload)  # a copy of its own for everybody
            if body.get("to") in (None, channel):
                self._put(channel, body["msg"])

    def _put(self, channel: str, message: dict[str, Any]) -> None:
        q = self.queue(channel)
        if q.full() and message is LOST:
            q.get_nowait()
        try:
            q.put_nowait(message)
        except asyncio.QueueFull:
            log.warning("live messages: %s is too slow, a message was dropped", channel)


class PostgresChannelLayer(BaseChannelLayer):
    extensions = ["groups", "flush"]

    def __init__(self, capacity: int = 100, expiry: int = 60, channel_capacity: Any = None, **_: Any) -> None:
        super().__init__(expiry=expiry, capacity=capacity, channel_capacity=channel_capacity)
        self.prefix = uuid.uuid4().hex
        self._ears: WeakKeyDictionary[asyncio.AbstractEventLoop, _Ear] = WeakKeyDictionary()

    def _ear(self) -> _Ear:
        loop = asyncio.get_running_loop()
        if loop not in self._ears:
            self._ears[loop] = _Ear(self.capacity)
        return self._ears[loop]

    # --- sending, from any thread
    def _tell(self, name: str, message: dict[str, Any], to: str | None = None) -> None:
        body = pgshared.dumps({"msg": message, **({"to": to} if to else {})})
        if len(body.encode()) > LONGEST:
            key = f"msg:{uuid.uuid4().hex}"
            pgshared.run("INSERT INTO shared_values (key, value, expires_at) "
                         "VALUES (%s, %s::jsonb, now() + make_interval(secs => %s))", key, body, self.expiry)
            body = pgshared.dumps({"ref": key})
        pgshared.tell(_topic(name), body)

    def tell_group(self, group: str, message: dict[str, Any]) -> None:
        """group_send() for ordinary code, without an event loop."""
        self.require_valid_group_name(group)
        self._tell(f"group:{group}", message)

    async def group_send(self, group: str, message: dict[str, Any]) -> None:
        await asyncio.to_thread(self.tell_group, group, message)

    async def send(self, channel: str, message: dict[str, Any]) -> None:
        self.require_valid_channel_name(channel)
        if "__asgi_channel__" in message:
            raise ValueError("__asgi_channel__ is a reserved key")
        ear = self._ears.get(asyncio.get_running_loop())
        if ear is not None and channel in ear.queues:
            try:
                ear.queues[channel].put_nowait(json.loads(pgshared.dumps(message)))
            except asyncio.QueueFull as exc:
                raise ChannelFull from exc
        else:
            await asyncio.to_thread(self._tell, f"channel:{self.non_local_name(channel)}", message, channel)

    # --- receiving
    async def new_channel(self, prefix: str = "specific") -> str:
        channel = f"{prefix}.{self.prefix}!{uuid.uuid4().hex}"
        self._ear().queue(channel)
        return channel

    async def receive(self, channel: str) -> dict[str, Any]:
        self.require_valid_channel_name(channel)
        ear = self._ear()
        if "!" not in channel:  # a name others can write to without being told it
            await ear.join(_topic(f"channel:{channel}"), channel)
        try:
            return await ear.queue(channel).get()
        except asyncio.CancelledError:  # the connection is over
            if ear.queues.get(channel) is not None and ear.queues[channel].empty():
                del ear.queues[channel]
            raise

    async def group_add(self, group: str, channel: str) -> None:
        self.require_valid_group_name(group)
        self.require_valid_channel_name(channel)
        ear = self._ear()
        ear.queue(channel)
        await ear.join(_topic(f"channel:{self.non_local_name(channel)}"), channel)
        await ear.join(_topic(f"group:{group}"), channel)

    async def group_discard(self, group: str, channel: str) -> None:
        self.require_valid_group_name(group)
        self.require_valid_channel_name(channel)
        ear = self._ear()
        await ear.leave(_topic(f"group:{group}"), channel)
        await ear.leave(_topic(f"channel:{self.non_local_name(channel)}"), channel)

    async def flush(self) -> None:
        """Forget everything on this event loop."""
        ear = self._ears.pop(asyncio.get_running_loop(), None)
        if ear is not None:
            await ear.close()
