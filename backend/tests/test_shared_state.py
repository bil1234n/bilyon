"""Several copies of the server without Redis: the shared values and live messages kept in PostgreSQL."""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.db import transaction
from django.test import override_settings

from apps.core import pgshared, throttle
from apps.core.authentication import user_from_socket_ticket
from apps.core.errors import BilyonError
from apps.core.pglayer import LONGEST, PostgresChannelLayer
from apps.core.pgshared import PostgresCache
from tests.softphone import SoftPhone

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def shared() -> Iterator[PostgresCache]:
    pgshared.close()  # earlier tests may have used another database
    cache = PostgresCache()
    yield cache
    cache.clear()
    pgshared.close()


def race(n: int, fn: object) -> list[object]:
    out: list[object] = []
    gate = threading.Barrier(n)

    def go() -> None:
        gate.wait()
        out.append(fn())  # type: ignore[operator]

    threads = [threading.Thread(target=go) for _ in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return out


def test_only_one_of_many_gets_it(shared: PostgresCache) -> None:
    assert race(24, lambda: shared.add("nonce", 1, 60)).count(True) == 1
    shared.set("ticket", "x", 60)
    assert race(24, lambda: shared.delete("ticket")).count(True) == 1
    shared.set("tries", 0, 60)
    race(24, lambda: shared.incr("tries"))
    assert shared.get("tries") == 24


def test_it_keeps_what_django_expects_of_a_cache(shared: PostgresCache) -> None:
    assert shared.get("none", "default") == "default" and not shared.has_key("none")
    shared.set("list", [1.5, {"a": None}], 60)
    assert shared.get("list") == [1.5, {"a": None}]
    assert shared.add("short", 1, 0.2) and not shared.add("short", 2, 60)
    time.sleep(0.3)
    assert shared.get("short") is None and not shared.delete("short")  # out of time is gone, though the row is there
    assert shared.add("short", 3, 60) and shared.get("short") == 3
    shared.set("forever", "x", None)
    shared.set("gone", "x", 0)
    assert shared.get_many(["forever", "gone", "list"]).keys() == {"forever", "list"}
    assert shared.touch("list", 0.1) and not shared.touch("none")
    time.sleep(0.2)
    assert pgshared.forget_expired() == 1 and shared.get("forever") == "x"
    with pytest.raises(ValueError, match="not found"):
        shared.incr("list")
    shared.set("k" * 400, 1, 60)
    assert shared.get("k" * 400) == 1 and shared.get("k" * 399 + "x") is None


def test_an_attempt_counts_even_when_its_request_is_rolled_back(shared: PostgresCache) -> None:
    with override_settings(CACHES={"default": {"BACKEND": "apps.core.pgshared.PostgresCache"}}):
        for _ in range(3):
            with pytest.raises(RuntimeError), transaction.atomic():
                throttle.hit("pin:someone", 3, 600)
                raise RuntimeError("the request fails")
        with pytest.raises(BilyonError) as e:
            throttle.hit("pin:someone", 3, 600)
        assert e.value.code == "RATE_LIMITED"


def test_a_signed_request_works_once_whichever_server_it_reaches(shared: PostgresCache) -> None:
    with override_settings(CACHES={"default": {"BACKEND": "apps.core.pgshared.PostgresCache"}}):
        p = SoftPhone("0911000777")
        p.signup("sharedstate")
        proof = {"Bilyon-Proof": p.proof("POST", "/v1/realtime/ticket", b"{}")}
        first, second = (p.post("/v1/realtime/ticket", {}, headers=proof) for _ in range(2))
        assert first.status_code == 200, first.text
        assert second.json()["error"]["code"] == "PROOF_REPLAYED"
        ticket = first.json()["ticket"]
        assert user_from_socket_ticket(ticket).handle == "sharedstate"
        with pytest.raises(BilyonError):  # a socket ticket opens one socket
            user_from_socket_ticket(ticket)


def test_a_dead_connection_is_replaced(shared: PostgresCache) -> None:
    shared.set("before", 1, 60)
    with psycopg.connect(**pgshared.address(pgshared.connections["default"].settings_dict)) as c:  # the database restarts
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                  "WHERE datname = current_database() AND pid <> pg_backend_pid()")
    assert shared.get("before") == 1


# --- live messages ------------------------------------------------------------------------------------------------
async def take(layer: PostgresChannelLayer, channel: str, seconds: float = 3) -> dict:
    return await asyncio.wait_for(layer.receive(channel), seconds)


async def test_messages_reach_every_server(shared: PostgresCache) -> None:
    one, two = PostgresChannelLayer(), PostgresChannelLayer()  # two copies of the server
    try:
        a, b, c = await one.new_channel(), await two.new_channel(), await two.new_channel()
        group = f"gesture.{uuid.uuid4()}"
        for layer, ch in ((one, a), (two, b), (two, c)):
            await layer.group_add(group, ch)
        await one.group_send(group, {"type": "gesture.event", "event": {"seq": 1, "name": "ብር"}})
        for layer, ch in ((one, a), (two, b), (two, c)):
            assert await take(layer, ch) == {"type": "gesture.event", "event": {"seq": 1, "name": "ብር"}}

        # in order, and from ordinary code too
        for n in range(30):
            await sync_to_async(two.tell_group)(group, {"type": "x", "n": n})
        assert [(await take(one, a))["n"] for _ in range(30)] == list(range(30))

        # who left hears nothing more; the others do
        [await take(two, ch) for ch in (b, c) for _ in range(30)]
        await two.group_discard(group, b)
        await one.group_send(group, {"type": "after"})
        assert (await take(two, c))["type"] == "after"
        with pytest.raises(asyncio.TimeoutError):
            await take(two, b, 0.3)

        # straight to one person on another server
        await one.send(c, {"type": "only.you"})
        assert await take(two, c) == {"type": "only.you"}
    finally:
        await one.flush()
        await two.flush()


async def test_a_message_too_long_for_a_notification_still_arrives(shared: PostgresCache) -> None:
    layer = PostgresChannelLayer()
    try:
        ch = await layer.new_channel()
        await layer.group_add("user.1", ch)
        long = {"type": "user.event", "event": {"text": "ሰላም" * LONGEST}}
        await layer.group_send("user.1", long)
        assert await take(layer, ch) == long
    finally:
        await layer.flush()


async def test_nobody_waits_in_silence_when_the_database_goes_away(shared: PostgresCache) -> None:
    layer = PostgresChannelLayer()
    try:
        ch = await layer.new_channel()
        await layer.group_add("user.2", ch)
        ear = layer._ear()
        pid = ear.conn.info.backend_pid  # type: ignore[union-attr]
        await asyncio.to_thread(pgshared.run, "SELECT pg_terminate_backend(%s)", pid)
        assert (await take(layer, ch))["type"] == "layer.lost"  # the consumer closes, and the app connects again
        again = await layer.new_channel()
        await layer.group_add("user.2", again)
        await layer.group_send("user.2", {"type": "back"})
        assert (await take(layer, again))["type"] == "back"
    finally:
        await layer.flush()


async def test_hanging_up_half_way_leaves_nothing_behind(shared: PostgresCache) -> None:
    layer = PostgresChannelLayer()
    try:
        keep = await layer.new_channel()
        await layer.group_add("user.3", keep)
        for _ in range(5):
            ch = await layer.new_channel()
            joining = asyncio.create_task(layer.group_add("user.4", ch))
            await asyncio.sleep(0)
            joining.cancel()
            with pytest.raises(asyncio.CancelledError):
                await joining
        await asyncio.sleep(0.3)
        assert not [t for t, here in layer._ear().members.items() if here - {keep}]
        await layer.group_send("user.3", {"type": "still.here"})  # and nobody else was cut off
        assert (await take(layer, keep))["type"] == "still.here"
    finally:
        await layer.flush()


def test_events_from_a_request_reach_a_socket_elsewhere(shared: PostgresCache) -> None:
    """What the gestures and the live balance do: a worker thread tells people who are connected to another server."""
    got: list[dict] = []

    async def other_server(ready: threading.Event) -> None:
        layer = PostgresChannelLayer()
        ch = await layer.new_channel()
        await layer.group_add("user.9", ch)
        ready.set()
        got.append(await take(layer, ch, 5))
        await layer.flush()

    ready = threading.Event()
    t = threading.Thread(target=lambda: asyncio.run(other_server(ready)))
    t.start()
    assert ready.wait(5)
    async_to_sync(PostgresChannelLayer().group_send)("user.9", {"type": "user.event", "event": {"n": 1}})
    t.join(6)
    assert got == [{"type": "user.event", "event": {"n": 1}}]
