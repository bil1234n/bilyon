"""Customer disputes: hold on open, merchant response, operations decision, acceptance, deadlines, withdrawal,
shortfall when the merchant has already paid out, and the guarantee that money is never returned twice."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.compliance.models import AuditLog
from apps.disputes import services
from apps.disputes.models import Dispute
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountKind
from apps.merchants import webhooks
from apps.merchants.models import Payment
from apps.notifications.models import Notification
from tests.conftest import Api, TestUser, balance, fund, step_up
from tests.test_merchants import Inbox, sk


@pytest.fixture
def inbox() -> Any:
    ib = Inbox()
    webhooks.set_transport(ib)
    yield ib
    webhooks.set_transport(None)


@pytest.fixture
def shop(client: Api, bob: TestUser) -> dict[str, Any]:
    r = client.post("/v1/merchants", {"name": "Bob's Coffee", "category": "food"}, headers=bob.h)
    keys = client.post("/v1/merchants/me/keys", {}, headers=bob.h).json()
    client.post("/v1/merchants/me/webhooks", {"url": "https://shop.example/hooks"}, headers=bob.h)
    return {"sk": keys["secret"]["key"], "code": r.json()["merchant"]["short_code"]}


def buy(client: Api, who: TestUser, shop: dict[str, Any], amount: int, key: str) -> dict[str, Any]:
    body = {"short_code": shop["code"], "amount": amount, "currency": "ETB"}
    r = client.post("/v1/pay/merchant", body, headers=who.idem(key))
    if r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED":
        tok = step_up(client, who, r.json()["error"]["detail"]["intent"])
        r = client.post("/v1/pay/merchant", body, headers={**who.idem(key), "X-Step-Up-Token": tok})
    assert r.status_code == 200, r.text
    return next(p for p in client.get("/v1/me/payments", headers=who.h).json()["items"] if p["amount"] == amount)


def merchant_balance(client: Api, bob: TestUser) -> int:
    return balance(client, bob, "ETB", "MERCHANT_BALANCE")


def open_(client: Api, who: TestUser, payment_id: str, **kw: Any) -> Any:
    body = {"payment_id": payment_id, "reason": "not_received", "note": "The beans never arrived at my office", **kw}
    return client.post("/v1/me/disputes", body, headers=who.h)


def test_respond_and_operations_decide_for_merchant(
    client: Api, alice: TestUser, bob: TestUser, shop: dict, inbox: Inbox
) -> None:
    fund(client, alice, "ETB", 100_000)
    pay = buy(client, alice, shop, 20_000, "disp-buy-0001")
    assert pay["disputable"] and pay["dispute"] is None
    before = merchant_balance(client, bob)
    r = open_(client, alice, pay["id"])
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "needs_response" and d["number"].startswith("DP-") and "customer" not in d
    held = min(before, 20_000)  # the balance is net of fees, so it can be a little short
    assert merchant_balance(client, bob) == before - held  # held, can't be paid out
    assert open_(client, alice, pay["id"]).json()["error"]["code"] == "DISPUTE_ALREADY_OPEN"
    # refunds can't touch the disputed money
    tx_ref = Payment.objects.get(id=pay["id"]).tx_ref
    assert (
        client.post("/v1/refunds", {"tx_ref": tx_ref}, headers={**sk(shop), "Idempotency-Key": "ref-disp-0001"}).json()[
            "error"
        ]["code"]
        == "INVALID_REFUND_AMOUNT"
    )

    listed = client.get("/v1/disputes", headers=sk(shop)).json()["items"]
    assert listed[0]["customer"]["handle"] == "alice" and listed[0]["held_amount"] == held
    short = client.post(f"/v1/disputes/{d['id']}/respond", {"response": "too short"}, headers=sk(shop))
    assert short.json()["error"]["code"] == "DISPUTE_RESPONSE_REQUIRED"
    resp = client.post(
        f"/v1/disputes/{d['id']}/respond",
        {
            "response": "Delivered to reception on Monday, signed by the guard.",
            "evidence": {"tracking_number": "ET-55102", "secret_field": "dropped"},
        },
        headers=sk(shop),
    ).json()
    assert resp["status"] == "under_review" and resp["evidence"] == {"tracking_number": "ET-55102"}

    staff = User.objects.create(handle="opsdisp", display_name="Ops", is_staff=True)
    with pytest.raises(Exception):
        services.decide(User.objects.get(id=alice.id), d["id"], "customer", "self-serve")
    services.decide(staff, d["id"], "merchant", "Signed delivery note provided")
    assert merchant_balance(client, bob) == before
    assert balance(client, alice, "ETB") == 80_000
    mine = client.get(f"/v1/me/disputes/{d['id']}", headers=alice.h).json()
    assert mine["status"] == "won" and mine["resolution_note"] == "Signed delivery note provided"
    assert AuditLog.objects.filter(action="dispute.decide").count() == 1
    with pytest.raises(Exception):
        services.decide(staff, d["id"], "customer", "second decision")  # closed
    webhooks.deliver_due()
    types = [e["type"] for e in inbox.events()]
    assert types[-3:] == ["dispute.created", "dispute.updated", "dispute.closed"]
    kinds = set(Notification.objects.filter(user_id=alice.id).values_list("kind", flat=True))
    assert {"dispute.updated", "dispute.resolved"} <= kinds
    assert Notification.objects.filter(user_id=bob.id, kind="dispute.created").exists()


def test_merchant_accepts_refunds_customer_once(client: Api, alice: TestUser, bob: TestUser, shop: dict) -> None:
    fund(client, alice, "ETB", 100_000)
    pay = buy(client, alice, shop, 30_000, "disp-buy-0002")
    d = open_(client, alice, pay["id"], reason="duplicate", amount=10_000).json()
    after = client.post(f"/v1/disputes/{d['id']}/accept", headers=sk(shop)).json()
    assert after["status"] == "lost"
    assert balance(client, alice, "ETB") == 80_000  # 100k - 30k + 10k
    assert Payment.objects.get(id=pay["id"]).amount_refunded == 10_000
    assert client.post(f"/v1/disputes/{d['id']}/accept", headers=sk(shop)).json()["error"]["code"] == "DISPUTE_CLOSED"
    assert open_(client, alice, pay["id"]).json()["error"]["code"] == "DISPUTE_ALREADY_OPEN"
    hist = client.get("/v1/transactions", headers=alice.h).json()["items"][0]
    assert hist["kind"] == "DISPUTE_RELEASE" and hist["amount"] == 10_000


def test_no_response_by_deadline_customer_wins_and_withdraw_releases(
    client: Api, alice: TestUser, bob: TestUser, carol: TestUser, shop: dict
) -> None:
    fund(client, alice, "ETB", 100_000)
    p1 = buy(client, alice, shop, 15_000, "disp-buy-0003")
    p2 = buy(client, alice, shop, 25_000, "disp-buy-0004")
    d1 = open_(client, alice, p1["id"]).json()
    d2 = open_(client, alice, p2["id"]).json()
    assert (
        client.post(f"/v1/me/disputes/{d1['id']}/withdraw", headers=carol.h).json()["error"]["code"]
        == "DISPUTE_NOT_FOUND"
    )
    before = merchant_balance(client, bob)
    assert client.post(f"/v1/me/disputes/{d1['id']}/withdraw", headers=alice.h).json()["status"] == "withdrawn"
    assert merchant_balance(client, bob) == before + 15_000
    assert services.expire_unanswered() == 0
    Dispute.objects.filter(id=d2["id"]).update(respond_by=timezone.now() - timedelta(minutes=1))
    late = client.post(f"/v1/disputes/{d2['id']}/respond", {"response": "x" * 30}, headers=sk(shop))
    assert late.json()["error"]["code"] == "DISPUTE_DEADLINE_PASSED"
    assert services.expire_unanswered() == 1
    assert balance(client, alice, "ETB") == 100_000 - 15_000 - 25_000 + 25_000
    assert Dispute.objects.get(id=d2["id"]).resolution_note.startswith("The business didn't respond")


def test_validation_window_and_ownership(
    client: Api, alice: TestUser, bob: TestUser, carol: TestUser, shop: dict, settings: Any
) -> None:
    fund(client, alice, "ETB", 100_000)
    pay = buy(client, alice, shop, 10_000, "disp-buy-0005")
    assert open_(client, carol, pay["id"]).json()["error"]["code"] == "PAYMENT_NOT_FOUND"
    assert open_(client, alice, pay["id"], note="bad").json()["error"]["code"] == "DISPUTE_NOTE_REQUIRED"
    assert open_(client, alice, pay["id"], amount=10_001).json()["error"]["code"] == "INVALID_DISPUTE_AMOUNT"
    Payment.objects.filter(id=pay["id"]).update(paid_at=timezone.now() - timedelta(days=61))
    assert open_(client, alice, pay["id"]).json()["error"]["code"] == "DISPUTE_WINDOW_CLOSED"
    assert client.get("/v1/me/payments", headers=alice.h).json()["items"][0]["disputable"] is False


def test_shortfall_after_payout_is_collected_then_recorded_as_platform_loss(
    client: Api, alice: TestUser, bob: TestUser, shop: dict
) -> None:
    fund(client, alice, "ETB", 100_000)
    pay = buy(client, alice, shop, 40_000, "disp-buy-0006")
    owner = User.objects.get(id=bob.id)
    mb = ledger.get_or_create_account(owner.id, AccountKind.MERCHANT_BALANCE, "ETB")
    with transaction.atomic():  # the business already paid everything out to its bank
        ledger.transfer(
            source=mb,
            destination=ledger.system(AccountKind.FUNDING, "ETB"),
            amount=Account.objects.get(id=mb.id).balance,
            kind="MERCHANT_PAYOUT",
        )
    d = open_(client, alice, pay["id"]).json()
    assert Dispute.objects.get(id=d["id"]).held_amount == 0
    buy(client, carol_or(client, "dave"), shop, 10_000, "disp-buy-0007")  # a later sale arrives
    net_sale = merchant_balance(client, bob)
    assert 0 < net_sale < 10_000  # after fees
    client.post(f"/v1/disputes/{d['id']}/accept", headers=sk(shop))
    assert balance(client, alice, "ETB") == 100_000  # customer made whole
    assert merchant_balance(client, bob) == 0
    assert Dispute.objects.get(id=d["id"]).platform_loss == 40_000 - net_sale
    totals: dict[str, int] = {}
    for a in Account.objects.filter(currency="ETB"):
        totals[a.kind] = totals.get(a.kind, 0) + a.balance
    assert sum(totals.values()) == 0  # still balanced


def carol_or(client: Api, handle: str) -> TestUser:
    from tests.conftest import register_user

    u = register_user(client, handle)
    fund(client, u, "ETB", 50_000)
    return u
