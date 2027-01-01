"""Paying many people at once: names are checked but never revealed, only the owner's phone can approve, and what can't
be paid comes back."""
from __future__ import annotations

import threading
from typing import Any

import pytest
from django.db import connections

from apps.accounts.models import User
from apps.ledger import reconcile
from apps.notifications.models import Notification
from apps.settlements import bulk
from apps.settlements.models import BulkItem
from tests.conftest import Api, TestUser, balance, confirmed, fund
from tests.test_disputes import buy, shop  # noqa: F401 (fixture)
from tests.test_merchants import sk

MB = "MERCHANT_BALANCE"
CSV = b"""Full name;Phone;Bank;Net pay;Note
Alice Tadesse;0911000001;;1,200.50;December
Carol Haile;0911000002;Bilyon;800;December
Samuel Bekele;1000123456789;Commercial Bank of Ethiopia;500;December
"""


@pytest.fixture
def rich(client: Api, alice: TestUser, bob: TestUser, carol: TestUser, shop: dict) -> int:  # noqa: F811
    fund(client, alice, "ETB", 500_000)
    buy(client, alice, shop, 400_000, "bulk-buy-001")
    User.objects.filter(id=alice.id).update(phone="+251911000001", display_name="Alice Tadese")
    User.objects.filter(id=carol.id).update(phone="+251911000002", display_name="Kebede Worku")
    return balance(client, bob, "ETB", MB)


def make(bob: TestUser, raw: bytes = CSV) -> Any:
    owner = User.objects.get(id=bob.id)
    b = bulk.create(owner.merchant, owner, "December salaries", bulk.read_csv(raw))
    b.refresh_from_db()
    return b


def approve(client: Api, who: TestUser, b: Any, **over: Any) -> Any:
    t = bulk.totals(b)
    return confirmed(client, who, f"/v1/bulk-payouts/{b.id}/approve",
                     {"amount": t["amount"] + t["fees"], "count": t["count"], **over})


def test_names_are_compared_not_revealed(client: Api, bob: TestUser, rich: int) -> None:
    b = make(bob)
    d = client.get(f"/v1/bulk-payouts/{b.id}", headers=bob.h).json()
    assert d["status"] == "ready" and (d["count"], d["amount"], d["fees"]) == (3, 250_050, 500)
    first, second, third = d["items"]
    assert first["match"] == "same" and first["found"] == "A. T."  # Tadesse, Tadese
    assert second["match"] == "different" and second["found"] == "K. W."
    assert "Kebede" not in client.get(f"/v1/bulk-payouts/{b.id}", headers=bob.h).text
    assert third["bank"] == "cbe" and third["fee"] == 500
    assert Notification.objects.filter(user_id=bob.id, kind="bulk_payout.ready").count() == 1


def test_only_the_owner_confirmed_and_only_what_they_saw(client: Api, alice: TestUser, bob: TestUser, rich: int,
                                                         shop: dict) -> None:  # noqa: F811
    b = make(bob)
    t = {"amount": 250_550, "count": 3, "accept_different_names": True}
    path = f"/v1/bulk-payouts/{b.id}/approve"
    assert client.post(path, t, headers=sk(shop)).status_code in (401, 403)  # an API key can't
    assert client.post(path, t, headers=bob.h).json()["error"]["code"] == "STEP_UP_REQUIRED"  # nor a session alone
    assert approve(client, alice, b).json()["error"]["code"] == "BULK_PAYOUT_NOT_FOUND"
    assert approve(client, bob, b).json()["error"]["code"] == "NAMES_DIFFERENT"
    assert approve(client, bob, b, amount=250_549, accept_different_names=True).json()["error"]["code"] == "BULK_PAYOUT_CHANGED"
    assert balance(client, bob, "ETB", MB) == rich
    r = approve(client, bob, b, accept_different_names=True)
    assert r.status_code == 200 and [i["status"] for i in r.json()["items"]] == ["paid", "paid", "sent"]
    assert balance(client, bob, "ETB", MB) == rich - 250_550
    assert balance(client, alice, "ETB") == 100_000 + 120_050
    n = Notification.objects.filter(user_id=alice.id).latest("id")
    assert n.title == "Bob's Coffee paid you 1,200.50 birr" and n.body == "December"
    assert Notification.objects.filter(user_id=alice.id, title__startswith="You received").count() == 0
    assert reconcile.run()["ok"]
    bulk.sweep(min_age_seconds=0)
    b.refresh_from_db()
    assert b.status == "DONE" and reconcile.run()["ok"]
    assert approve(client, bob, b, accept_different_names=True).status_code in (200, 409)
    assert balance(client, bob, "ETB", MB) == rich - 250_550  # never twice


def test_what_comes_back_comes_back_with_its_fee(client: Api, bob: TestUser, rich: int) -> None:
    b = make(bob, b"name,account,bank,amount\nTigist Haile,1000123459999,cbe,700\n")
    assert approve(client, bob, b, accept_different_names=True).status_code == 200
    assert balance(client, bob, "ETB", MB) == rich - 70_500
    bulk.sweep(min_age_seconds=0)
    it = BulkItem.objects.get(batch=b)
    assert it.status == "FAILED" and "closed" in it.reason
    assert balance(client, bob, "ETB", MB) == rich and reconcile.run()["ok"]


def test_problem_rows_block_until_removed(client: Api, bob: TestUser, rich: int) -> None:
    b = make(bob, b"Alice,0911000001,,100\nAlice again,0911000001,,100\nNobody,0999999999,,50\nX,12,cbe,5\nY,0911000002,,abc\n")
    d = client.get(f"/v1/bulk-payouts/{b.id}", headers=bob.h).json()
    assert [bool(i["reason"]) for i in d["items"]] == [False, True, True, True, True]
    assert approve(client, bob, b, accept_different_names=True).json()["error"]["code"] == "BULK_PAYOUT_PROBLEMS"
    for i in d["items"][1:]:
        bulk.remove_item(b.merchant, b.id, i["id"])
    assert approve(client, bob, b, accept_different_names=True).json()["paid"] == 1


def test_not_enough_money_moves_nothing(client: Api, bob: TestUser, rich: int) -> None:
    b = make(bob, b"Alice,0911000001,,99999\n")
    assert approve(client, bob, b, accept_different_names=True).json()["error"]["code"] == "INSUFFICIENT_FUNDS"
    b.refresh_from_db()
    assert b.status == "READY" and balance(client, bob, "ETB", MB) == rich


def test_two_senders_never_pay_twice(client: Api, alice: TestUser, bob: TestUser, rich: int, settings: Any) -> None:
    b = make(bob, b"Alice Tadesse,0911000001,,100\n")
    settings.BILYON["RUN_INLINE"] = False
    owner = User.objects.get(id=bob.id)
    from unittest.mock import patch

    with patch("apps.settlements.bulk.later"):
        bulk.approve(owner, b.id, amount=10_000, count=1, accept_different=False)
    settings.BILYON["RUN_INLINE"] = True

    def go() -> None:
        try:
            bulk.send(b.id)
        finally:
            connections.close_all()

    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert balance(client, alice, "ETB") == 110_000 and reconcile.run()["ok"]


def test_api_prepares_but_cannot_approve(client: Api, bob: TestUser, rich: int, shop: dict) -> None:  # noqa: F811
    body = {"title": "Prizes", "items": [{"name": "Alice Tadesse", "phone_number": "0911000001", "amount": 5_000}]}
    r = client.post("/v1/bulk-payouts", body, headers=sk(shop, **{"Idempotency-Key": "bulk-api-0001"}))
    assert r.status_code == 201 and r.json()["source"] == "api"
    again = client.post("/v1/bulk-payouts", body, headers=sk(shop, **{"Idempotency-Key": "bulk-api-0001"}))
    assert again.json()["id"] == r.json()["id"]
    assert client.post(f"/v1/bulk-payouts/{r.json()['id']}/cancel", headers=sk(shop)).json()["status"] == "cancelled"


@pytest.mark.parametrize("a,b,want", [
    ("Hiwot Tadesse", "HIWOT TADESE BEKELE", "same"), ("Ato Kaleb Assefa", "Kaleb Asefa", "same"),
    ("Kaleb Assefa", "Kaleb Girma", "close"), ("Kaleb Assefa", "Tigist Haile", "different"), ("", "Kaleb", "different")])
def test_name_comparison(a: str, b: str, want: str) -> None:
    assert bulk.compare(a, b) == want
