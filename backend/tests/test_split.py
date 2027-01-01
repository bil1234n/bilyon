from __future__ import annotations

import time
import uuid
from typing import Any

import pytest

from apps.accounts.models import User
from apps.core import geo
from apps.split import services as split
from tests.conftest import Api, TestUser, balance, confirmed, fund

NAIROBI = (-1.28638, 36.81723)


def test_geohash_known_values_and_roundtrip() -> None:
    assert geo.encode(57.64911, 10.40744, 11) == "u4pruydqqvj"
    lat, lon, dlat, dlon = geo.decode("u4pruydqqvj")
    assert abs(lat - 57.64911) <= dlat and abs(lon - 10.40744) <= dlon
    assert geo.encode(*NAIROBI, 7) == geo.encode(*NAIROBI, 9)[:7]  # prefix property


def test_geohash_neighbours_cross_cell_and_antimeridian() -> None:
    n = geo.neighbours(geo.encode(*NAIROBI, 7))
    assert len(n) == 9 and geo.encode(*NAIROBI, 7) in n
    east = geo.neighbours(geo.encode(0.0, 179.9999, 5))
    assert any(geo.decode(h)[1] < 0 for h in east)  # wraps to the western hemisphere


def test_split_shares_sum_exactly() -> None:
    payer, a, b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    s = split.split_shares(10_000, [payer, a, b], payer)
    assert s[a] == s[b] == 3_333 and s[payer] == 3_334 and sum(s.values()) == 10_000
    with pytest.raises(Exception):
        split.split_shares(0, [payer], payer)


def _clock_offset(client: Api) -> int:
    t0 = int(time.time() * 1000)
    server = (client.get("/v1/time")).json()["server_ms"]
    t1 = int(time.time() * 1000)
    return server - (t0 + t1) // 2


def test_shake_to_split_groups_pays_and_settles(client: Api, alice: TestUser, bob: TestUser,
                                                      carol: TestUser) -> None:
    for u in (bob, carol):
        fund(client, u, "ETB", 10_000)
    off = _clock_offset(client)
    now = int(time.time() * 1000)
    # Alice holds the bill. Bob is 1 cell over (boundary), Carol shakes 400 ms later.
    ga = (client.post("/v1/split/shakes", headers=alice.h, json={
        "client_ts_ms": now, "clock_offset_ms": off, "lat": NAIROBI[0], "lon": NAIROBI[1],
        "total_amount": 9_000, "currency": "ETB"})).json()
    neighbour = sorted(geo.neighbours(ga["geohash"]) - {ga["geohash"]})[0]
    gb = (client.post("/v1/split/shakes", headers=bob.h, json={
        "client_ts_ms": now + 150, "clock_offset_ms": off, "geohash": neighbour})).json()
    gc = (client.post("/v1/split/shakes", headers=carol.h, json={
        "client_ts_ms": now + 400, "clock_offset_ms": off, "lat": NAIROBI[0], "lon": NAIROBI[1]})).json()
    assert ga["group_id"] == gb["group_id"] == gc["group_id"]

    r = client.post(f"/v1/split/groups/{ga['group_id']}/pay", headers=bob.h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "SPLIT_OPEN"

    # fast-forward past the window
    split.view_group(uuid.UUID(ga["group_id"]), User.objects.get(id=alice.id), server_now_ms=ga["closes_at_ms"] + 1)
    view = (client.get(f"/v1/split/groups/{ga['group_id']}", headers=bob.h)).json()
    assert view["status"] == "CLOSED" and view["payer"] == "alice"
    assert sorted(m["share_amount"] for m in view["members"]) == [3_000, 3_000, 3_000]

    for u in (bob, carol):
        r = confirmed(client, u, f"/v1/split/groups/{ga['group_id']}/pay", None)
        assert r.status_code == 200 and r.json()["amount"] == 3_000
    again = client.post(f"/v1/split/groups/{ga['group_id']}/pay", headers=bob.h)
    assert again.status_code == 200  # idempotent
    assert balance(client, alice, "ETB") == 6_000
    assert balance(client, bob, "ETB") == 7_000


def test_far_apart_or_late_shakes_form_separate_groups(client: Api, alice: TestUser,
                                                             bob: TestUser) -> None:
    now = int(time.time() * 1000)
    g1 = (client.post("/v1/split/shakes", headers=alice.h, json={
        "client_ts_ms": now, "lat": NAIROBI[0], "lon": NAIROBI[1]})).json()
    g2 = (client.post("/v1/split/shakes", headers=bob.h, json={
        "client_ts_ms": now, "lat": 9.03, "lon": 38.74})).json()  # Addis Ababa
    assert g1["group_id"] != g2["group_id"]


def test_clock_skew_rejected(client: Api, alice: TestUser) -> None:
    r = client.post("/v1/split/shakes", headers=alice.h, json={
        "client_ts_ms": int(time.time() * 1000) - 60_000, "lat": NAIROBI[0], "lon": NAIROBI[1]})
    assert r.json()["error"]["code"] == "SHAKE_CLOCK_SKEW"


def test_lonely_shake_cancels(client: Api, alice: TestUser) -> None:
    g = (client.post("/v1/split/shakes", headers=alice.h, json={
        "client_ts_ms": int(time.time() * 1000), "lat": NAIROBI[0], "lon": NAIROBI[1],
        "total_amount": 100, "currency": "ETB"})).json()
    view = split.view_group(uuid.UUID(g["group_id"]), User.objects.get(id=alice.id),
                            server_now_ms=g["closes_at_ms"] + 1)
    assert view["status"] == "CANCELLED"


# ---------------------------------------------------------------- splitting a bill between people you choose


def _bill(client: Api, user: TestUser, people: list[dict[str, Any]], total: int = 1000, key: str | None = None,
          **more: Any) -> Any:
    return client.post("/v1/split/bills", {"total_amount": total, "currency": "USD", "memo": "Dinner", "people": people,
                                           **more}, headers=user.idem(key))


def test_bill_asks_everyone_for_a_share_and_tracks_who_paid(client: Api, alice: TestUser, bob: TestUser,
                                                            carol: TestUser) -> None:
    fund(client, bob, "USD", 5000)
    r = _bill(client, alice, [{"handle": bob.handle}, {"handle": f"@{carol.handle}"}])
    assert r.status_code == 201, r.text
    bill = r.json()
    assert [p["amount"] for p in bill["people"]] == [333, 333] and bill["own_share"] == 334  # odd santim is the owner's
    assert bill["asked"] == 666 and bill["collected"] == 0 and not bill["settled"]
    inbox = client.get("/v1/requests", {"direction": "incoming"}, headers=bob.h).json()["items"]
    assert inbox[0]["bill_id"] == bill["id"] and inbox[0]["memo"] == "Dinner"
    paid = confirmed(client, bob, f"/v1/requests/{inbox[0]['id']}/pay", None)
    assert paid.status_code == 200, paid.text
    # Chala settled in cash, so the owner takes them off the bill.
    theirs = next(p for p in bill["people"] if p["handle"] == carol.handle)
    client.post(f"/v1/requests/{theirs['request_id']}/cancel", headers=alice.h)
    now = client.get(f"/v1/split/bills/{bill['id']}", headers=alice.h).json()
    assert {p["handle"]: p["status"] for p in now["people"]} == {bob.handle: "paid", carol.handle: "removed"}
    assert now["settled"] and now["collected"] == 333 == now["asked"]
    assert client.get("/v1/split/bills", headers=alice.h).json()["items"][0]["id"] == bill["id"]
    assert client.get(f"/v1/split/bills/{bill['id']}", headers=bob.h).status_code == 404  # only the owner sees it


def test_bill_shares_can_be_set_by_hand(client: Api, alice: TestUser, bob: TestUser, carol: TestUser) -> None:
    r = _bill(client, alice, [{"handle": bob.handle, "amount": 700}, {"handle": carol.handle}])
    assert [p["amount"] for p in r.json()["people"]] == [700, 150] and r.json()["own_share"] == 150
    r = _bill(client, alice, [{"handle": bob.handle}, {"handle": carol.handle}], total=1001, include_me=False)
    assert [p["amount"] for p in r.json()["people"]] == [501, 500] and r.json()["own_share"] == 0


@pytest.mark.parametrize(("people", "code"), [
    ([{"handle": "BOB", "amount": 1200}], "SPLIT_INVALID"), ([], "SPLIT_PEOPLE"),
    ([{"handle": "BOB"}, {"handle": "@BOB"}], "SPLIT_PEOPLE"), ([{"handle": "ALICE"}], "REQUEST_SELF"),
    ([{"handle": "nobody_here"}], "USER_NOT_FOUND")])
def test_bill_refuses_what_does_not_add_up(client: Api, alice: TestUser, bob: TestUser, people: list[dict[str, Any]],
                                          code: str) -> None:
    names = {"BOB": bob.handle, "@BOB": f"@{bob.handle.title()}", "ALICE": alice.handle}
    r = _bill(client, alice, [{**p, "handle": names.get(p["handle"], p["handle"])} for p in people])
    assert r.status_code >= 400 and r.json()["error"]["code"] == code
    assert not client.get("/v1/requests", headers=bob.h).json()["items"]  # nobody was asked for part of a broken bill


def test_sending_the_same_bill_twice_asks_once_and_reminders_are_rare(client: Api, alice: TestUser, bob: TestUser
                                                                      ) -> None:
    first, again = (_bill(client, alice, [{"handle": bob.handle}], key="same-key-123") for _ in range(2))
    assert first.json()["id"] == again.json()["id"]
    assert len(client.get("/v1/requests", headers=bob.h).json()["items"]) == 1
    url = f"/v1/split/bills/{first.json()['id']}/remind"
    assert client.post(url, headers=alice.h).status_code == 200
    assert client.post(url, headers=alice.h).json()["error"]["code"] == "SPLIT_REMINDED"
    titles = [n["title"] for n in client.get("/v1/notifications", headers=bob.h).json()["items"]]
    assert any("still waiting" in t for t in titles)
