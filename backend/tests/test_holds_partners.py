"""Charging later (hotel deposits, deliveries) and sharing a sale with partners."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.utils import timezone

from apps.ledger import reconcile
from apps.merchants import services
from apps.merchants.models import Payment
from apps.notifications.models import Notification
from tests.conftest import Api, TestUser, balance, fund
from tests.test_merchants import Inbox, inbox, pay_checkout, shop, sk  # noqa: F401 (fixtures)

MB = "MERCHANT_BALANCE"


def held(client: Api, alice: TestUser, shop: dict, ref: str, amount: int = 100_000, **more: Any) -> str:  # noqa: F811
    p = client.post("/v1/checkout/initialize", {"amount": amount, "currency": "ETB", "tx_ref": ref, "capture": "manual",
                                                **more}, headers=sk(shop)).json()
    r = pay_checkout(client, alice, p["id"], f"hold-key-{ref}")
    assert r.status_code == 200 and r.json()["status"] == "authorized", r.text
    return p["id"]


def test_set_aside_then_charge_less_and_the_rest_comes_back(client: Api, alice: TestUser, bob: TestUser,
                                                            shop: dict) -> None:  # noqa: F811
    fund(client, alice, "ETB", 150_000)
    held(client, alice, shop, "room-1")
    assert balance(client, alice, "ETB") == 50_000 and balance(client, bob, "ETB", MB) == 0
    assert reconcile.run()["ok"]
    more = client.post("/v1/checkout/room-1/capture", {"amount": 100_001}, headers=sk(shop))
    assert more.json()["error"]["code"] == "INVALID_CAPTURE_AMOUNT"
    r = client.post("/v1/checkout/room-1/capture", {"amount": 80_000}, headers=sk(shop)).json()
    assert (r["status"], r["amount"], r["authorized_amount"], r["fee"]) == ("succeeded", 80_000, 100_000, 1_200)
    again = client.post("/v1/checkout/room-1/capture", {"amount": 80_000}, headers=sk(shop))
    assert again.status_code == 200 and again.json()["amount"] == 80_000  # a retry changes nothing
    assert client.post("/v1/checkout/room-1/capture", {"amount": 70_000}, headers=sk(shop)).status_code == 409
    assert balance(client, alice, "ETB") == 70_000 and balance(client, bob, "ETB", MB) == 78_800
    n = Notification.objects.filter(user_id=alice.id, kind="payment.charged").get()
    assert "800.00 birr" in n.title and "200.00 birr" in n.body
    assert reconcile.run()["ok"]


def test_letting_go_and_forgetting_both_return_the_money(client: Api, alice: TestUser, shop: dict) -> None:  # noqa: F811
    fund(client, alice, "ETB", 200_000)
    held(client, alice, shop, "a")
    held(client, alice, shop, "b")
    assert balance(client, alice, "ETB") == 0
    assert client.post("/v1/checkout/a/cancel", headers=sk(shop)).json()["status"] == "cancelled"
    assert services.release_uncaptured() == 0  # b still has a week
    Payment.objects.filter(tx_ref="b").update(capture_before=timezone.now() - timedelta(seconds=1))
    assert services.release_uncaptured() == 1
    assert balance(client, alice, "ETB") == 200_000
    assert client.post("/v1/checkout/b/capture", {}, headers=sk(shop)).json()["error"]["code"] == "NOT_CAPTURABLE"
    assert reconcile.run()["ok"]


def partner(client: Api, bob: TestUser, carol: TestUser, **rule: Any) -> str:
    code = client.post("/v1/merchants", {"name": "Carol's Delivery", "category": "transport"}, headers=carol.h
                       ).json()["merchant"]["short_code"]
    p = client.post("/v1/partners", {"short_code": code, **rule}, headers=bob.h)
    assert p.status_code == 201, p.text
    return p.json()["id"]


def test_a_partner_gets_its_share_and_gives_it_back(client: Api, alice: TestUser, bob: TestUser, carol: TestUser,
                                                    shop: dict) -> None:  # noqa: F811
    fund(client, alice, "ETB", 300_000)
    pid = partner(client, bob, carol, percent=20)
    body = {"amount": 100_000, "currency": "ETB", "tx_ref": "s1", "shares": [{"partner": pid}]}
    r = client.post("/v1/checkout/initialize", body, headers=sk(shop))
    assert r.json()["error"]["code"] == "PARTNER_NOT_FOUND"  # hasn't agreed yet
    assert Notification.objects.filter(user_id=carol.id, kind="partner.invited").exists()
    assert client.post(f"/v1/partners/{pid}", {"accept": True}, headers=bob.h).status_code == 404  # only she can
    assert client.post(f"/v1/partners/{pid}", {"accept": True}, headers=carol.h).json()["status"] == "active"
    p = client.post("/v1/checkout/initialize", body, headers=sk(shop)).json()
    r = pay_checkout(client, alice, p["id"], "share-key-1").json()
    assert (r["fee"], r["net"], r["shares"][0]["amount"]) == (1_500, 78_500, 20_000)
    assert balance(client, bob, "ETB", MB) == 78_500 and balance(client, carol, "ETB", MB) == 20_000
    client.post("/v1/refunds", {"tx_ref": "s1", "amount": 50_000}, headers=sk(shop, **{"Idempotency-Key": "sref-0001"}))
    assert balance(client, bob, "ETB", MB) == 38_500 and balance(client, carol, "ETB", MB) == 10_000
    # Carol moved the rest out: the business covers her part, and the customer still gets everything back
    client.post("/v1/merchants/me/payouts", {"amount": 10_000, "currency": "ETB"}, headers=carol.idem())
    fund(client, alice, "ETB", 50_000)
    pay_checkout(client, alice, client.post("/v1/checkout/initialize", {"amount": 50_000, "currency": "ETB"},
                                            headers=sk(shop)).json()["id"], "topup-key-1")
    before = balance(client, bob, "ETB", MB)
    r = client.post("/v1/refunds", {"tx_ref": "s1"}, headers=sk(shop, **{"Idempotency-Key": "sref-0002"}))
    assert r.json()["amount"] == 50_000 and balance(client, bob, "ETB", MB) == before - 50_000
    assert reconcile.run()["ok"]


def test_every_sale_and_limits(client: Api, alice: TestUser, bob: TestUser, carol: TestUser, shop: dict) -> None:  # noqa: F811
    fund(client, alice, "ETB", 100_000)
    pid = partner(client, bob, carol, amount=3_000, every_sale=True)
    client.post(f"/v1/partners/{pid}", {"accept": True}, headers=carol.h)
    r = client.post("/v1/pay/merchant", {"short_code": shop["code"], "amount": 10_000, "currency": "ETB"},
                    headers=alice.idem()).json()
    assert r["shares"][0]["amount"] == 3_000 and balance(client, carol, "ETB", MB) == 3_000
    # a sale smaller than the fixed share isn't shared at all, and an explicit share that doesn't fit is refused
    small = client.post("/v1/pay/merchant", {"short_code": shop["code"], "amount": 2_000, "currency": "ETB"},
                        headers=alice.idem()).json()
    assert small["shares"] == []
    big = client.post("/v1/checkout/initialize", {"amount": 10_000, "currency": "ETB",
                                                  "shares": [{"partner": pid, "amount": 9_900}]}, headers=sk(shop))
    assert big.json()["error"]["code"] == "SHARES_TOO_LARGE"
    assert client.delete(f"/v1/partners/{pid}", headers=carol.h).status_code == 204
    last = client.post("/v1/pay/merchant", {"short_code": shop["code"], "amount": 10_000, "currency": "ETB"},
                       headers=alice.idem()).json()
    assert last["shares"] == [] and reconcile.run()["ok"]


def test_charging_less_shares_less(client: Api, alice: TestUser, bob: TestUser, carol: TestUser, shop: dict,  # noqa: F811
                                   inbox: Inbox) -> None:  # noqa: F811
    from apps.merchants import webhooks

    fund(client, alice, "ETB", 100_000)
    pid = partner(client, bob, carol, percent=50)
    client.post(f"/v1/partners/{pid}", {"accept": True}, headers=carol.h)
    held(client, alice, shop, "late", shares=[{"partner": pid}])
    client.post("/v1/checkout/late/capture", {"amount": 10_000}, headers=sk(shop))
    assert balance(client, carol, "ETB", MB) == 5_000 and balance(client, alice, "ETB") == 90_000
    webhooks.deliver_due()
    assert [e["type"] for e in inbox.events()] == ["payment.authorized", "payment.succeeded"]
    assert reconcile.run()["ok"]
