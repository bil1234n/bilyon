"""Gesture rooms over WebSockets (Django Channels), driven by in-process communicators."""
from __future__ import annotations

import asyncio
import statistics
import time
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator

from apps.gestures.routing import websocket_urlpatterns
from apps.gestures.services import gesture_intent
from tests.conftest import Api, TestUser, balance, fund, socket_ticket, step_up

APP = URLRouter(websocket_urlpatterns)


class Peer:
    def __init__(self, comm: WebsocketCommunicator) -> None:
        self.comm = comm
        self.last_seq = 0

    async def recv(self, timeout: float = 3.0) -> dict[str, Any]:
        msg = await self.comm.receive_json_from(timeout=timeout)
        msg["_rx"] = time.perf_counter()
        if msg.get("type") == "state":
            self.last_seq = max(self.last_seq, msg["seq"])
        return msg

    async def expect(self, mtype: str, state: str | None = None, timeout: float = 3.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            msg = await self.recv(max(0.05, deadline - time.monotonic()))
            if msg.get("type") == mtype and (state is None or msg.get("state") == state):
                return msg

    async def send(self, **msg: Any) -> float:
        t = time.perf_counter()
        await self.comm.send_json_to(msg)
        return t

    async def close(self) -> None:
        await self.comm.disconnect()


async def join(sid: str, user: TestUser, last_seq: int | None = None) -> Peer:
    ticket = await sync_to_async(socket_ticket)(Api(), user)
    q = f"?ticket={ticket}" + (f"&last_seq={last_seq}" if last_seq is not None else "")
    comm = WebsocketCommunicator(APP, f"/v1/ws/gestures/{sid}{q}")
    connected, _ = await comm.connect()
    assert connected
    p = Peer(comm)
    await p.expect("snapshot")
    return p


async def session(client: Api, thrower: TestUser, amount: int, receiver: str = "bob",
                  kind: str = "FLICK") -> str:
    r = await sync_to_async(client.post)("/v1/gestures", headers=thrower.h, json={
        "kind": kind, "amount": amount, "currency": "ETB", "receiver_handle": receiver})
    assert r.status_code == 201, r.text
    return r.json()["id"]


afund = sync_to_async(fund)
abalance = sync_to_async(balance)


@pytest.mark.asyncio
async def test_flick_happy_path_and_fanout_latency(client: Api, alice: TestUser, bob: TestUser) -> None:
    await afund(client, alice, "ETB", 10_000)
    sid = await session(client, alice, 2_500)
    a, b = await join(sid, alice), await join(sid, bob)
    await a.expect("peer")

    latencies = []
    for _ in range(20):  # repeated UWB re-locks measure thrower -> receiver fan-out (incl. the DB commit)
        t0 = await a.send(type="transition", state="LOCKED", payload={"distance_m": 1.2, "azimuth_deg": 3.0,
                                                                      "source": "uwb"})
        msg = await b.expect("state", "LOCKED")
        latencies.append((msg["_rx"] - t0) * 1000)
    p95 = statistics.quantiles(latencies, n=20)[18]
    assert p95 < 50, f"fan-out p95 {p95:.1f} ms"

    await a.send(type="transition", state="FLICKED", payload={"velocity": [0.1, 2.9, 0.2], "speed": 2.9})
    await b.expect("state", "FLICKED")
    flight = await b.expect("state", "IN_FLIGHT")
    assert flight["by"] == "server" and "flight_deadline_ms" in flight["payload"]
    await b.send(type="transition", state="CAUGHT")
    caught = await a.expect("state", "CAUGHT")
    await b.expect("state", "CAUGHT")
    assert caught["payload"]["amount"] == 2_500
    assert await abalance(client, bob, "ETB") == 2_500
    assert await abalance(client, alice, "ETB") == 7_500
    await b.send(type="transition", state="CAUGHT")
    assert (await b.expect("error"))["code"] == "GESTURE_TERMINAL"
    await a.close()
    await b.close()


@pytest.mark.asyncio
async def test_illegal_transitions_and_roles(client: Api, alice: TestUser, bob: TestUser, carol: TestUser) -> None:
    sid = await session(client, alice, 100)
    a, b = await join(sid, alice), await join(sid, bob)
    await b.send(type="transition", state="LOCKED", payload={"distance_m": 1})
    assert (await b.expect("error"))["code"] == "GESTURE_WRONG_ROLE"
    await a.send(type="transition", state="CAUGHT")
    assert (await a.expect("error"))["code"] == "GESTURE_ILLEGAL_TRANSITION"
    await a.send(type="transition", state="LOCKED", payload={})
    assert (await a.expect("error"))["code"] == "GESTURE_BAD_PAYLOAD"
    ticket = await sync_to_async(socket_ticket)(client, carol)
    stranger = WebsocketCommunicator(APP, f"/v1/ws/gestures/{sid}?ticket={ticket}")
    await stranger.connect()
    assert (await stranger.receive_json_from())["code"] == "GESTURE_FORBIDDEN"
    assert (await stranger.receive_output())["type"] == "websocket.close"
    bad = WebsocketCommunicator(APP, f"/v1/ws/gestures/{sid}?ticket=garbage")
    await bad.connect()
    assert (await bad.receive_json_from())["code"] == "TICKET_INVALID"
    await a.close()
    await b.close()


@pytest.mark.asyncio
async def test_receiver_drop_mid_flight_resumes_and_catches(client: Api, alice: TestUser, bob: TestUser) -> None:
    await afund(client, alice, "ETB", 5_000)
    sid = await session(client, alice, 1_000)
    a, b = await join(sid, alice), await join(sid, bob)
    await a.send(type="transition", state="LOCKED", payload={"distance_m": 0.8})
    await b.expect("state", "LOCKED")
    seen = b.last_seq
    await b.close()  # network drop
    await a.expect("peer")
    await a.send(type="transition", state="FLICKED", payload={"speed": 3.1})
    await a.expect("state", "IN_FLIGHT")
    b2 = await join(sid, bob)  # back within the grace window
    await b2.send(type="resume", last_seq=seen)
    snap = await b2.expect("snapshot")
    assert [e["state"] for e in snap["missed"]] == ["FLICKED", "IN_FLIGHT"]
    assert snap["state"] == "IN_FLIGHT"
    reconnected = await a.expect("peer")
    assert reconnected["event"] == "reconnected"
    await b2.send(type="transition", state="CAUGHT")
    await a.expect("state", "CAUGHT")
    assert await abalance(client, bob, "ETB") == 1_000
    await a.close()
    await b2.close()


@pytest.mark.asyncio
async def test_receiver_lost_aborts_without_moving_money(client: Api, alice: TestUser, bob: TestUser) -> None:
    await afund(client, alice, "ETB", 5_000)
    sid = await session(client, alice, 1_000)
    a, b = await join(sid, alice), await join(sid, bob)
    await a.send(type="transition", state="LOCKED", payload={"distance_m": 0.8})
    await a.send(type="transition", state="FLICKED", payload={"speed": 3.1})
    await b.expect("state", "IN_FLIGHT")
    await b.close()
    aborted = await a.expect("state", "ABORTED", timeout=3)
    assert aborted["payload"]["reason"] == "RECEIVER_LOST"
    assert await abalance(client, alice, "ETB") == 5_000
    await a.close()


@pytest.mark.asyncio
async def test_thrower_drop_after_flick_receiver_still_catches(client: Api, alice: TestUser, bob: TestUser) -> None:
    await afund(client, alice, "ETB", 5_000)
    sid = await session(client, alice, 1_000)
    a, b = await join(sid, alice), await join(sid, bob)
    await a.send(type="transition", state="LOCKED", payload={"distance_m": 0.8})
    await a.send(type="transition", state="FLICKED", payload={"speed": 3.1})
    await b.expect("state", "IN_FLIGHT")
    await a.close()
    await asyncio.sleep(0.6)  # beyond the grace period
    await b.send(type="transition", state="CAUGHT")
    await b.expect("state", "CAUGHT")
    a2 = await join(sid, alice)
    await a2.send(type="resume", last_seq=0)
    assert (await a2.expect("snapshot"))["state"] == "CAUGHT"
    assert await abalance(client, bob, "ETB") == 1_000
    await a2.close()
    await b.close()


@pytest.mark.asyncio
async def test_flight_timeout_and_insufficient_funds(client: Api, alice: TestUser, bob: TestUser, carol: TestUser
                                                      ) -> None:
    await afund(client, alice, "ETB", 500)
    sid = await session(client, alice, 400)
    a, b = await join(sid, alice), await join(sid, bob)
    await a.send(type="transition", state="LOCKED", payload={"distance_m": 1})
    await a.send(type="transition", state="FLICKED", payload={})
    msg = await b.expect("state", "ABORTED", timeout=3)
    assert msg["payload"]["reason"] == "FLIGHT_TIMEOUT"

    sid2 = await session(client, alice, 4_000)  # more than Alice has
    a2, b2 = await join(sid2, alice), await join(sid2, bob)
    await a2.send(type="transition", state="LOCKED", payload={"distance_m": 1})
    await a2.send(type="transition", state="FLICKED", payload={})
    assert (await a2.expect("error"))["code"] == "INSUFFICIENT_FUNDS"  # told before anything flies

    sid3 = await session(client, alice, 400)  # enough when thrown, spent before it's caught
    a3, b3 = await join(sid3, alice), await join(sid3, bob)
    await a3.send(type="transition", state="LOCKED", payload={"distance_m": 1})
    await a3.send(type="transition", state="FLICKED", payload={})
    await b3.expect("state", "IN_FLIGHT")
    spent = await sync_to_async(client.post)("/v1/transfers", {"to_handle": "carol", "amount": 300, "currency": "ETB"},
                                             headers=alice.idem())
    assert spent.status_code == 201, spent.text
    await b3.send(type="transition", state="CAUGHT")
    assert (await a3.expect("state", "ABORTED"))["payload"]["reason"] == "INSUFFICIENT_FUNDS"
    # Bob learns that it was stopped, not what Alice has in her wallet.
    assert (await b3.expect("state", "ABORTED"))["payload"]["reason"] == "PAYER_STOPPED"
    assert await abalance(client, bob, "ETB") == 0
    for p in (a, b, a2, b2, a3, b3):
        await p.close()


@pytest.mark.asyncio
async def test_large_flick_needs_biometric_step_up(client: Api, alice: TestUser, bob: TestUser) -> None:
    await afund(client, alice, "ETB", 100_000)
    sid = await session(client, alice, 75_000, kind="GRAB")
    a, b = await join(sid, alice), await join(sid, bob)
    await a.send(type="transition", state="LOCKED", payload={"distance_m": 0.05, "source": "nfc"})
    await a.send(type="transition", state="FLICKED", payload={})
    assert (await a.expect("error"))["code"] == "STEP_UP_REQUIRED"
    token = await sync_to_async(step_up)(client, alice, gesture_intent(sid, 75_000, "ETB"))
    await a.send(type="transition", state="FLICKED", payload={"step_up_token": token})
    await b.expect("state", "IN_FLIGHT")
    await b.send(type="transition", state="CAUGHT")
    await a.expect("state", "CAUGHT")
    assert await abalance(client, bob, "ETB") == 75_000
    await a.close()
    await b.close()


@pytest.mark.asyncio
async def test_picked_by_name_their_phone_is_told_and_nobody_needs_a_distance_chip(
        client: Api, alice: TestUser, bob: TestUser) -> None:
    from apps.events.consumers import UserEventsConsumer

    await afund(client, alice, "ETB", 5_000)
    nobody = await sync_to_async(client.post)("/v1/gestures", headers=alice.h, json={
        "kind": "FLICK", "amount": 100, "currency": "ETB"})
    assert nobody.status_code == 400, nobody.text  # the payer always says who

    ticket = await sync_to_async(socket_ticket)(client, bob)
    phone = WebsocketCommunicator(UserEventsConsumer.as_asgi(), f"/v1/ws/events?ticket={ticket}")
    await phone.connect()
    assert (await phone.receive_json_from())["type"] == "hello"
    waiting = sync_to_async(lambda: client.get("/v1/gestures/incoming", headers=bob.h).json()["items"])

    sid = await session(client, alice, 2_500)
    assert await waiting() == []  # not until she has confirmed and her phone is in the room
    a = await join(sid, alice)
    told = await phone.receive_json_from()
    assert told["event"] == "gesture.incoming"
    assert told["data"] == {"session_id": sid, "from": "alice", "name": "Alice", "verified": False, "amount": 2_500,
                            "currency": "ETB"}
    assert await waiting() == [told["data"]]

    await a.send(type="transition", state="LOCKED", payload={"source": "named"})
    assert (await a.expect("error"))["code"] == "GESTURE_NO_RECEIVER"  # his phone isn't there yet
    b = await join(sid, bob)
    await a.expect("peer")
    await a.send(type="transition", state="LOCKED", payload={"source": "named", "distance_m": 99})
    assert (await b.expect("state", "LOCKED"))["payload"] == {"source": "named"}
    await a.send(type="transition", state="FLICKED", payload={"speed": 2.2})
    await b.expect("state", "IN_FLIGHT")
    await b.send(type="transition", state="CAUGHT")
    await a.expect("state", "CAUGHT")
    assert await abalance(client, bob, "ETB") == 2_500
    assert await waiting() == []
    for p in (a, b):
        await p.close()
    await phone.disconnect()


@pytest.mark.asyncio
async def test_not_now(client: Api, alice: TestUser, bob: TestUser, carol: TestUser) -> None:
    sid = await session(client, alice, 100)
    a = await join(sid, alice)
    stranger = await sync_to_async(client.post)(f"/v1/gestures/{sid}/decline", headers=carol.h)
    assert stranger.status_code == 404
    r = await sync_to_async(client.post)(f"/v1/gestures/{sid}/decline", headers=bob.h)
    assert r.json() == {"declined": True}
    assert (await a.expect("state", "ABORTED"))["payload"]["reason"] == "DECLINED"
    again = await sync_to_async(client.post)(f"/v1/gestures/{sid}/decline", headers=bob.h)
    assert again.status_code == 200  # saying it twice is fine
    await a.close()


@pytest.mark.asyncio
async def test_a_throw_the_fraud_rules_refuse(client: Api, alice: TestUser, bob: TestUser, settings: Any) -> None:
    from apps.compliance.models import RiskCase

    settings.BILYON = {**settings.BILYON, "RISK_VELOCITY_MAX_10MIN": 0}
    await afund(client, alice, "ETB", 5_000)
    sid = await session(client, alice, 1_000)
    a, b = await join(sid, alice), await join(sid, bob)
    await a.send(type="transition", state="LOCKED", payload={"source": "named"})
    await a.send(type="transition", state="FLICKED", payload={})
    await b.expect("state", "IN_FLIGHT")
    await b.send(type="transition", state="CAUGHT")
    assert (await a.expect("state", "ABORTED"))["payload"]["reason"] == "RISK_BLOCKED"
    assert (await b.expect("state", "ABORTED"))["payload"]["reason"] == "PAYER_STOPPED"
    case = await RiskCase.objects.aget(user_id=alice.id)  # and somebody looks at it
    assert (case.rule, case.decision) == ("velocity", "BLOCK")
    assert await abalance(client, alice, "ETB") == 5_000
    await a.close()
    await b.close()


@pytest.mark.asyncio
async def test_a_very_large_throw_needs_both_factors(client: Api, alice: TestUser, bob: TestUser, settings: Any,
                                                     monkeypatch: Any) -> None:
    """As with every other payment: one confirmation isn't enough once fingerprint and PIN are both set up."""
    from apps.core import stepup

    settings.BILYON = {**settings.BILYON, "STEP_UP_STRONG_MINOR": 50_000}
    monkeypatch.setattr(stepup, "methods_for", lambda _u: ["pin", "bio", "passkey"])
    await afund(client, alice, "ETB", 100_000)
    sid = await session(client, alice, 75_000)
    a, b = await join(sid, alice), await join(sid, bob)
    await a.send(type="transition", state="LOCKED", payload={"source": "named"})
    token = await sync_to_async(step_up)(client, alice, gesture_intent(sid, 75_000, "ETB"))
    await a.send(type="transition", state="FLICKED", payload={"step_up_token": token})
    refused = await a.expect("error")
    assert refused["code"] == "STEP_UP_REQUIRED" and "and your PIN" in refused["message"]
    await a.close()
    await b.close()


@pytest.mark.asyncio
async def test_every_socket_gets_a_gap_free_ordered_stream(client: Api, alice: TestUser, bob: TestUser) -> None:
    """Even if the channel layer delivers out of order, each socket sees seq 1, 2, 3, ... exactly once."""
    from channels.layers import get_channel_layer

    from apps.gestures.consumers import group_name

    sid = await session(client, alice, 100)
    a, b = await join(sid, alice), await join(sid, bob)
    for _ in range(3):
        await a.send(type="transition", state="LOCKED", payload={"distance_m": 1})
    got = [ (await b.expect("state"))["seq"] for _ in range(3)]
    assert got == [1, 2, 3]
    # Replay an old event through the layer: it must be dropped, not re-delivered.
    await get_channel_layer().group_send(group_name(sid), {"type": "gesture.event", "event": {
        "type": "state", "state": "LOCKED", "seq": 2, "by": "x", "payload": {}, "server_ts": 0}})
    await a.send(type="ping", t=9)
    assert (await a.expect("pong"))["t"] == 9
    assert await b.comm.receive_nothing(timeout=0.2)
    await a.close()
    await b.close()


@pytest.mark.asyncio
async def test_sweeper_finishes_rooms_whose_timers_were_lost(client: Api, alice: TestUser, bob: TestUser) -> None:
    """Simulates a crashed worker: the in-process timer never fires, so `bilyon_sweep` must finish the room."""
    from datetime import timedelta

    from django.utils import timezone

    from apps.gestures import services
    from apps.gestures.models import GestureSession

    await afund(client, alice, "ETB", 1_000)
    sid = await session(client, alice, 100)
    a, b = await join(sid, alice), await join(sid, bob)
    await a.send(type="transition", state="LOCKED", payload={"distance_m": 1})
    await a.send(type="transition", state="FLICKED", payload={})
    await b.expect("state", "IN_FLIGHT")
    await sync_to_async(GestureSession.objects.filter(id=sid).update)(
        flight_deadline=timezone.now() - timedelta(seconds=1))
    finished = await sync_to_async(services.sweep_stale)()
    assert [(str(s), [e["state"] for e in evs]) for s, evs in finished] == [(sid, ["ABORTED"])]
    await a.close()
    await b.close()
