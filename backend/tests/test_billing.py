"""Test/live mode, payment links, invoices, subscriptions with dunning, request logs."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.accounts import phone as phone_svc
from apps.billing import services as billing
from apps.billing.models import Invoice, Subscription
from apps.merchants import webhooks
from apps.merchants.models import ApiRequestLog, Payment
from tests.conftest import Api, TestUser, balance, fund, step_up
from tests.test_merchants import Inbox, pay_checkout


@pytest.fixture
def inbox() -> Any:
    ib = Inbox()
    webhooks.set_transport(ib)
    yield ib
    webhooks.set_transport(None)


@pytest.fixture
def sms() -> Any:
    out: list[tuple[str, str]] = []
    phone_svc.set_sms_sender(lambda to, msg: out.append((to, msg)))
    yield out
    phone_svc.set_sms_sender(None)


@pytest.fixture
def shop(client: Api, bob: TestUser) -> dict[str, Any]:
    client.post("/v1/merchants", {"name": "Bob's Gym", "category": "services"}, headers=bob.h)
    live = client.post("/v1/merchants/me/keys", {}, headers=bob.h).json()["secret"]["key"]
    test = client.post("/v1/merchants/me/keys", {"livemode": False}, headers=bob.h).json()["secret"]["key"]
    return {
        "live": {"Authorization": f"Bearer {live}"},
        "test": {"Authorization": f"Bearer {test}"},
        "live_key": live,
        "test_key": test,
    }


def test_test_mode_is_isolated_and_never_moves_money(
    client: Api, alice: TestUser, bob: TestUser, shop: dict, inbox: Inbox
) -> None:
    assert shop["test_key"].startswith("bsk_test_") and shop["live_key"].startswith("bsk_live_")
    client.post(
        "/v1/merchants/me/webhooks", {"url": "https://shop.example/test-hook", "livemode": False}, headers=bob.h
    )
    client.post("/v1/merchants/me/webhooks", {"url": "https://shop.example/live-hook"}, headers=bob.h)
    # Same tx_ref may exist once per mode.
    t = client.post(
        "/v1/checkout/initialize", {"amount": 5_000, "currency": "ETB", "tx_ref": "o-1"}, headers=shop["test"]
    ).json()
    live = client.post(
        "/v1/checkout/initialize", {"amount": 5_000, "currency": "ETB", "tx_ref": "o-1"}, headers=shop["live"]
    )
    assert t["livemode"] is False and live.status_code == 201 and live.json()["livemode"] is True
    # A real wallet can't pay a test payment.
    fund(client, alice, "ETB", 10_000)
    assert pay_checkout(client, alice, t["id"]).json()["error"]["code"] == "TEST_MODE_PAYMENT"
    # Simulator completes it; test keys only see test data.
    assert (
        client.post(f"/v1/public/checkout/{t['id']}/simulate", {"outcome": "success"}).json()["status"] == "succeeded"
    )
    assert (
        client.post(f"/v1/public/checkout/{live.json()['id']}/simulate", {"outcome": "success"}).json()["error"]["code"]
        == "LIVE_PAYMENT"
    )
    v = client.get("/v1/checkout/verify/o-1", headers=shop["test"]).json()
    assert v["status"] == "succeeded" and v["fee"] == 75
    assert client.get("/v1/checkout/verify/o-1", headers=shop["live"]).json()["status"] == "pending"
    assert balance(client, bob, "ETB", "MERCHANT_BALANCE") == 0  # no real money
    test_dash = client.get("/v1/merchants/me?mode=test", headers=bob.h).json()
    assert test_dash["livemode"] is False and test_dash["balances"] == [{"currency": "ETB", "balance": 4_925}]
    # Magic test phone numbers
    t2 = client.post(
        "/v1/checkout/initialize", {"amount": 1_000, "currency": "ETB", "tx_ref": "o-2"}, headers=shop["test"]
    ).json()
    assert (
        client.post("/v1/checkout/o-2/push", {"phone_number": "0900000002"}, headers=shop["test"]).json()["status"]
        == "failed"
    )
    bad = client.post(
        "/v1/checkout/initialize", {"amount": 1_000, "currency": "ETB", "tx_ref": "o-3"}, headers=shop["test"]
    )
    assert (
        client.post("/v1/checkout/o-3/push", {"phone_number": "0911223344"}, headers=shop["test"]).json()["error"][
            "code"
        ]
        == "TEST_PHONE_REQUIRED"
        and bad.status_code == 201
    )
    # Test refund needs no ledger
    r = client.post(
        "/v1/refunds", {"tx_ref": "o-1", "amount": 1_000}, headers={**shop["test"], "Idempotency-Key": "test-refund-1"}
    )
    assert r.status_code == 201 and r.json()["livemode"] is False and r.json()["entry_id"] is None
    # Events only reach the endpoint of their own mode.
    webhooks.deliver_due()
    urls = {c["url"] for c in inbox.calls}
    assert urls == {"https://shop.example/test-hook"} and t2["livemode"] is False
    # Request log, per mode
    logs = ApiRequestLog.objects.filter(livemode=False)
    assert logs.filter(path="/v1/checkout/initialize", status=201).count() == 3
    assert logs.filter(error_code="TEST_PHONE_REQUIRED").exists()
    listed = client.get("/v1/merchants/me/logs?mode=test", headers=bob.h).json()["items"]
    assert listed and listed[0]["source"] == "api"


def test_payment_link_fixed_and_open_amount_with_cap(client: Api, alice: TestUser, bob: TestUser, shop: dict) -> None:
    fund(client, alice, "ETB", 100_000)
    link = client.post(
        "/v1/payment_links",
        {"title": "Concert ticket", "currency": "ETB", "amount": 30_000, "max_payments": 1},
        headers=shop["live"],
    ).json()
    assert link["url"].endswith(f"/l/{link['slug']}") and link["deep_link"] == f"bilyon://link/{link['slug']}"
    co = client.post(f"/v1/pay/links/{link['slug']}", {}, headers=alice.h)
    assert co.status_code == 201 and co.json()["channel"] == "link" and co.json()["amount"] == 30_000
    assert pay_checkout(client, alice, co.json()["id"]).json()["status"] == "succeeded"
    after = client.get(f"/v1/payment_links/{link['id']}", headers=shop["live"]).json()
    assert after["payments_count"] == 1 and after["total_collected"] == 30_000 and after["active"] is False
    sold_out = client.post(f"/v1/pay/links/{link['slug']}", {}, headers=alice.h)
    assert sold_out.status_code == 410
    tip = client.post(
        "/v1/payment_links", {"title": "Tip jar", "currency": "ETB", "min_amount": 1_000}, headers=shop["live"]
    ).json()
    assert client.post(f"/v1/pay/links/{tip['slug']}", {}, headers=alice.h).json()["error"]["code"] == "AMOUNT_REQUIRED"
    assert (
        client.post(f"/v1/pay/links/{tip['slug']}", {"amount": 500}, headers=alice.h).json()["error"]["code"]
        == "AMOUNT_TOO_LOW"
    )
    assert client.post(f"/v1/pay/links/{tip['slug']}", {"amount": 2_500}, headers=alice.h).json()["amount"] == 2_500
    # Hosted page: fixed amount redirects straight to a checkout
    page = client.c.get(f"/l/{tip['slug']}")
    assert page.status_code == 200 and b"Tip jar" in page.content
    assert client.c.get("/l/nope").status_code == 404


def test_invoice_lifecycle_sms_vat_pay_and_void(
    client: Api, alice: TestUser, bob: TestUser, shop: dict, inbox: Inbox, sms: list
) -> None:
    from apps.accounts.models import User

    User.objects.filter(id=alice.id).update(phone="+251911000111")
    client.post("/v1/merchants/me/webhooks", {"url": "https://shop.example/hook"}, headers=bob.h)
    fund(client, alice, "ETB", 500_000)
    due = (timezone.localdate() + timedelta(days=7)).isoformat()
    inv = client.post(
        "/v1/invoices",
        {
            "customer_name": "Alice W",
            "customer_phone": "0911000111",
            "currency": "ETB",
            "due_date": due,
            "tax_bps": 1500,
            "items": [
                {"description": "Design", "quantity": 2, "unit_amount": 50_000},
                {"description": "Hosting", "unit_amount": 10_000},
            ],
        },
        headers=shop["live"],
    ).json()
    assert inv["number"] == "INV-0001" and inv["status"] == "draft"
    assert (inv["subtotal"], inv["tax"], inv["total"]) == (110_000, 16_500, 126_500)
    assert client.get(f"/v1/pay/invoices/{inv['id']}", headers=alice.h).status_code == 404  # drafts are private
    sent = client.post(f"/v1/invoices/{inv['id']}/send", headers=shop["live"]).json()
    assert sent["status"] == "open" and sms and "INV-0001" in sms[-1][1] and sms[-1][0] == "+251911000111"
    assert [i["number"] for i in client.get("/v1/me/invoices", headers=alice.h).json()["items"]] == ["INV-0001"]
    co = client.post(f"/v1/pay/invoices/{inv['id']}", headers=alice.h).json()
    again = client.post(f"/v1/pay/invoices/{inv['id']}", headers=alice.h).json()
    assert co["id"] == again["id"] and co["amount"] == 126_500  # pending checkout reused
    assert pay_checkout(client, alice, co["id"]).json()["status"] == "succeeded"
    paid = client.get("/v1/invoices?status=paid", headers=shop["live"]).json()["items"]
    assert paid[0]["number"] == "INV-0001" and paid[0]["paid_at"]
    assert (
        client.post(f"/v1/invoices/{inv['id']}/void", headers=shop["live"]).json()["error"]["code"]
        == "INVOICE_NOT_OPEN"
    )
    page = client.c.get(f"/i/{inv['id']}")
    assert page.status_code == 200 and b"Paid" in page.content and b"VAT" in page.content
    # Second invoice: numbering, void, overdue reminder
    inv2 = client.post(
        "/v1/invoices",
        {
            "customer_name": "Carol",
            "customer_phone": "0922000222",
            "currency": "ETB",
            "due_date": due,
            "items": [{"description": "Consulting", "unit_amount": 5_000}],
            "send": True,
        },
        headers=shop["live"],
    ).json()
    assert inv2["number"] == "INV-0002"
    Invoice.objects.filter(id=inv2["id"]).update(due_date=timezone.localdate() - timedelta(days=2))
    assert billing.remind_overdue() == 1 and billing.remind_overdue() == 0
    assert "overdue" in sms[-1][1]
    assert client.post(f"/v1/invoices/{inv2['id']}/void", headers=shop["live"]).json()["status"] == "void"
    webhooks.deliver_due()
    assert {"invoice.sent", "invoice.paid", "invoice.voided", "payment.succeeded"} <= {
        e["type"] for e in inbox.events()
    }


def test_subscription_mandate_renewal_dunning_and_cancel(
    client: Api, alice: TestUser, bob: TestUser, shop: dict, inbox: Inbox
) -> None:
    fund(client, alice, "ETB", 120_000)
    client.post("/v1/merchants/me/webhooks", {"url": "https://shop.example/hook"}, headers=bob.h)
    plan = client.post(
        "/v1/plans", {"name": "Gym monthly", "amount": 50_000, "currency": "ETB"}, headers=shop["live"]
    ).json()
    assert plan["every"] == "month"
    # Mandate always needs confirmation, even below the step-up threshold.
    r = client.post("/v1/me/subscriptions", {"plan_id": plan["id"]}, headers=alice.h)
    assert r.status_code == 401 and r.json()["error"]["detail"]["intent"]["type"] == "mandate"
    tok = step_up(client, alice, r.json()["error"]["detail"]["intent"])
    sub = client.post(
        "/v1/me/subscriptions", {"plan_id": plan["id"]}, headers={**alice.h, "X-Step-Up-Token": tok}
    ).json()
    assert sub["status"] == "active" and balance(client, alice, "ETB") == 70_000
    again = client.post("/v1/me/subscriptions", {"plan_id": plan["id"]}, headers={**alice.h, "X-Step-Up-Token": tok})
    assert again.json()["error"]["code"] == "STEP_UP_USED"  # one confirmation, one mandate
    tok = step_up(client, alice, r.json()["error"]["detail"]["intent"])
    dup = client.post("/v1/me/subscriptions", {"plan_id": plan["id"]}, headers={**alice.h, "X-Step-Up-Token": tok})
    assert dup.json()["error"]["code"] == "ALREADY_SUBSCRIBED"

    # Renewal: period ends -> charged automatically, no PIN.
    s = Subscription.objects.get(id=sub["id"])
    Subscription.objects.filter(id=s.id).update(current_period_end=timezone.now() - timedelta(minutes=1))
    assert billing.renew_due() == {"renewed": 1, "failed": 0, "canceled": 0}
    assert balance(client, alice, "ETB") == 20_000
    assert billing.renew_due() == {"renewed": 0, "failed": 0, "canceled": 0}  # not due again
    # Next renewal fails (20,000 < 50,000): past due, retried after 1/3/5 days, then cancelled.
    Subscription.objects.filter(id=s.id).update(current_period_end=timezone.now() - timedelta(minutes=1))
    assert billing.renew_due()["failed"] == 1
    s.refresh_from_db()
    assert s.status == "PAST_DUE" and s.failed_attempts == 1 and s.next_retry_at > timezone.now()
    assert billing.renew_due()["failed"] == 0  # waits for the retry time
    for expected in ("failed", "failed", "canceled"):
        Subscription.objects.filter(id=s.id).update(next_retry_at=timezone.now() - timedelta(seconds=1))
        assert billing.renew_due()[expected] == 1
    s.refresh_from_db()
    assert s.status == "CANCELED" and s.cancel_reason == "payment_failed"
    assert Payment.objects.filter(channel="SUBSCRIPTION", status="SUCCEEDED").count() == 2

    # Re-subscribe after cancellation is allowed; cancel at period end from the app.
    fund(client, alice, "ETB", 100_000)
    tok = step_up(client, alice, r.json()["error"]["detail"]["intent"])
    sub2 = client.post(
        "/v1/me/subscriptions", {"plan_id": plan["id"]}, headers={**alice.h, "X-Step-Up-Token": tok}
    ).json()
    c = client.post(f"/v1/me/subscriptions/{sub2['id']}/cancel", {}, headers=alice.h).json()
    assert c["status"] == "active" and c["cancel_at_period_end"] is True
    Subscription.objects.filter(id=sub2["id"]).update(current_period_end=timezone.now() - timedelta(minutes=1))
    assert billing.renew_due()["canceled"] == 1
    webhooks.deliver_due()
    types = [e["type"] for e in inbox.events()]
    assert {"subscription.created", "subscription.renewed", "subscription.past_due", "subscription.canceled"} <= set(
        types
    )
    merchant_view = client.get("/v1/subscriptions", headers=shop["live"]).json()["items"]
    assert len(merchant_view) == 2


def test_trial_and_month_end_dates() -> None:
    from datetime import UTC, datetime

    jan31 = datetime(2027, 1, 31, 10, 0, tzinfo=UTC)
    assert billing._add_interval(jan31, "month", 1).day == 28  # noqa: SLF001
    assert billing._add_interval(jan31, "year", 1) == datetime(2028, 1, 31, 10, 0, tzinfo=UTC)  # noqa: SLF001
    assert billing._add_interval(jan31, "week", 2) == jan31 + timedelta(weeks=2)  # noqa: SLF001
