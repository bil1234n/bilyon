"""Merchant web dashboard: two-factor sign-in, onboarding, every page, actions, CSV export, test/live isolation."""

from __future__ import annotations

from typing import Any

import pytest
from django.test import Client

from apps.accounts import phone as phone_svc
from apps.accounts.models import OtpChallenge, User
from apps.merchants import services
from apps.merchants.models import Merchant, Payment
from tests.conftest import Api, TestUser, fund
from tests.softphone import SoftPhone
from tests.test_merchants import pay_checkout


@pytest.fixture
def owner(client: Api) -> dict[str, Any]:
    phone_svc.set_sms_sender(lambda *_: None)
    p = SoftPhone("0912121212", device_id="tsion-phone")
    p.signup("tsion", "638291", "Tsion Bekele")
    yield {"user": User.objects.get(handle="tsion"), "phone": p}
    phone_svc.set_sms_sender(None)


def web_login(c: Client, phone: str = "0912121212", pin: str = "638291") -> Any:
    OtpChallenge.objects.all().delete()  # skip the resend cooldown between tests
    r = c.post("/dashboard/login", {"step": "phone", "phone": phone})
    assert r.status_code == 200 and b"Enter the code" in r.content
    r = c.post("/dashboard/login", {"step": "code", "code": r.context["dev_code"]})
    assert r.status_code == 200 and b"Enter your PIN" in r.content
    return c.post("/dashboard/login", {"step": "pin", "pin": pin})


def test_sign_in_needs_sms_and_pin_then_onboards_into_test_mode(owner: dict) -> None:
    c = Client()
    assert c.get("/dashboard/").status_code == 302  # login required
    # An unknown number looks the same until the SMS code proves who is asking.
    r = c.post("/dashboard/login", {"step": "phone", "phone": "0999999999"})
    assert b"Enter the code" in r.content
    r = c.post("/dashboard/login", {"step": "code", "code": r.context["dev_code"]})
    assert b"has no Bilyon wallet yet" in r.content
    bad = web_login(c, pin="000009")
    assert bad.status_code == 200 and b"Wrong PIN" in bad.content
    ok = web_login(c)
    assert ok.status_code == 302 and ok["Location"] == "/dashboard/"
    assert c.get("/dashboard/")["Location"] == "/dashboard/welcome"
    r = c.post("/dashboard/welcome", {"name": "Tsion Bakery", "category": "food"})
    assert r["Location"] == "/dashboard/"
    m = Merchant.objects.get(owner=owner["user"])
    assert m.api_keys.filter(livemode=False).count() == 1  # starts with test keys
    home = c.get("/dashboard/")
    assert home.status_code == 200 and b"Test mode." in home.content and b"Tsion Bakery" in home.content
    assert owner["user"].security_events.filter(kind="LOGIN", detail__method="dashboard").exists()


def test_all_pages_render_and_core_actions(owner: dict, client: Api, alice: TestUser) -> None:
    c = Client()
    web_login(c)
    c.post("/dashboard/welcome", {"name": "Tsion Bakery", "category": "food"})
    m = Merchant.objects.get(owner=owner["user"])
    c.post("/dashboard/mode/live", {"back": "/dashboard/"})
    fund(client, alice, "ETB", 100_000)
    p = services.initialize(m, amount=20_000, currency="ETB", title="Birthday cake", tx_ref="cake-1")
    pay_checkout(client, alice, str(p.id))
    for url in [
        "/dashboard/",
        "/dashboard/payments",
        "/dashboard/payments?status=succeeded&q=alice&days=7",
        f"/dashboard/payments/{p.id}",
        "/dashboard/payments/new",
        "/dashboard/customers",
        "/dashboard/links",
        "/dashboard/invoices",
        "/dashboard/subscriptions",
        "/dashboard/payouts",
        "/dashboard/settings",
        "/dashboard/developers?tab=keys",
        "/dashboard/developers?tab=webhooks",
        "/dashboard/developers?tab=deliveries",
        "/dashboard/developers?tab=logs",
        "/dashboard/developers?tab=events",
        "/dashboard/developers?tab=docs",
    ]:
        r = c.get(url)
        assert r.status_code == 200, url
    detail = c.get(f"/dashboard/payments/{p.id}").content.decode()
    assert "Birthday cake" in detail and "197.00 ETB" in detail  # net of 1.5%
    assert "Alice" in c.get("/dashboard/customers").content.decode()

    # Partial refund from the dashboard
    r = c.post(f"/dashboard/payments/{p.id}", {"action": "refund", "amount": "50.00", "reason": "Cracked"})
    assert r.status_code == 302
    p.refresh_from_db()
    assert p.amount_refunded == 5_000

    # CSV export
    csv = b"".join(c.get("/dashboard/payments.csv").streaming_content).decode()
    assert csv.splitlines()[0].startswith("created_at,ref_id") and "cake-1" in csv

    # Live keys: created once, secret shown once
    c.post("/dashboard/developers?tab=keys", {"action": "keys"})
    page = c.get("/dashboard/developers?tab=keys").content.decode()
    assert "bsk_live_" in page and "Shown once" in page
    assert "Shown once" not in c.get("/dashboard/developers?tab=keys").content.decode()

    # Links / invoices / plans from the dashboard
    c.post("/dashboard/links", {"title": "Bread box", "amount": "120", "currency": "ETB"})
    c.post(
        "/dashboard/invoices",
        {
            "action": "create",
            "customer_name": "Hotel Sheraton",
            "currency": "ETB",
            "item_desc": ["Pastries", ""],
            "item_qty": ["40", "1"],
            "item_price": ["25.00", ""],
            "tax": "15",
            "send": "0",
        },
    )
    c.post(
        "/dashboard/subscriptions",
        {
            "action": "plan",
            "name": "Weekly bread",
            "amount": "300",
            "currency": "ETB",
            "interval": "week",
            "interval_count": "1",
            "trial_days": "0",
        },
    )
    assert "Bread box" in c.get("/dashboard/links").content.decode()
    inv_page = c.get("/dashboard/invoices").content.decode()
    assert "INV-0001" in inv_page and "1,150.00 ETB" in inv_page  # 40 x 25 + 15% VAT
    assert "Weekly bread" in c.get("/dashboard/subscriptions").content.decode()

    # Settings
    c.post(
        "/dashboard/settings",
        {"name": "Tsion Bakery & Cafe", "category": "food", "brand_color": "#0F766E", "support_phone": "+251111234567"},
    )
    m.refresh_from_db()
    assert m.name == "Tsion Bakery & Cafe" and m.brand_color == "#0F766E"


def test_test_mode_pages_show_only_test_data_and_simulate(owner: dict) -> None:
    c = Client()
    web_login(c)
    c.post("/dashboard/welcome", {"name": "Tsion Bakery", "category": "food"})
    m = Merchant.objects.get(owner=owner["user"])
    live = services.initialize(m, amount=1_000, currency="ETB", tx_ref="live-1")
    r = c.post("/dashboard/payments/new", {"amount": "75.50", "currency": "ETB", "title": "Test order"})
    test_p = Payment.objects.get(livemode=False)
    assert r["Location"] == f"/dashboard/payments/{test_p.id}" and test_p.amount == 7_550
    listing = c.get("/dashboard/payments").content.decode()
    assert "Test order" in listing and live.ref_id not in listing
    c.post(f"/dashboard/payments/{test_p.id}", {"action": "simulate", "outcome": "success"})
    test_p.refresh_from_db()
    assert test_p.status == "SUCCEEDED"
    # Payouts are live-only
    r = c.post("/dashboard/payouts", {"amount": "10", "currency": "ETB"}, follow=True)
    assert b"only available in live mode" in r.content


def test_other_merchants_payments_are_not_reachable(owner: dict, client: Api, bob: TestUser) -> None:
    client.post("/v1/merchants", {"name": "Bob's Coffee"}, headers=bob.h)
    other = services.initialize(Merchant.objects.get(owner__handle="bob"), amount=1_000, currency="ETB")
    c = Client()
    web_login(c)
    c.post("/dashboard/welcome", {"name": "Tsion Bakery", "category": "food"})
    r = c.get(f"/dashboard/payments/{other.id}", follow=True)
    assert b"Payment not found" in r.content
