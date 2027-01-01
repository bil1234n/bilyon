"""Bank payouts: verified accounts, fees, in-transit -> paid / returned, schedules, idempotency, the HTTP rail."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import date
from typing import Any

import httpx
import pytest

from apps.accounts.models import User
from apps.ledger import reconcile
from apps.merchants.models import Merchant
from apps.notifications.models import Notification
from apps.settlements import rails, services
from apps.settlements.models import BankPayout
from tests.conftest import Api, TestUser, balance, fund
from tests.test_disputes import buy, shop  # noqa: F401 (fixture)
from tests.test_merchants import sk

H = {"Content-Type": "application/json"}


def mb(client: Api, bob: TestUser) -> int:
    return balance(client, bob, "ETB", "MERCHANT_BALANCE")


@pytest.fixture
def sales(client: Api, alice: TestUser, bob: TestUser, shop: dict) -> int:  # noqa: F811
    fund(client, alice, "ETB", 500_000)
    buy(client, alice, shop, 300_000, "po-buy-0001")
    return mb(client, bob)


def test_add_account_verifies_name_and_alerts_owner(client: Api, bob: TestUser, shop: dict) -> None:  # noqa: F811
    assert {b["code"] for b in client.get("/v1/banks", headers=bob.h).json()["items"]} >= {"cbe", "telebirr"}
    bad = client.post("/v1/bank_accounts", {"bank": "cbe", "account_number": "12345"}, headers=bob.h)
    assert bad.json()["error"]["code"] == "BANK_ACCOUNT_INVALID"
    missing = client.post("/v1/bank_accounts", {"bank": "cbe", "account_number": "1000123450000"}, headers=bob.h)
    assert missing.json()["error"]["code"] == "BANK_ACCOUNT_NOT_FOUND"
    name = client.post(
        "/v1/bank_accounts/resolve", {"bank": "cbe", "account_number": "1000 1234 5678 9"}, headers=bob.h
    ).json()["account_name"]
    a = client.post("/v1/bank_accounts", {"bank": "cbe", "account_number": "1000-1234-5678-9"}, headers=bob.h).json()
    assert a["account_name"] == name and a["is_default"] and a["account_number_masked"].endswith("6789")
    assert (
        client.post("/v1/bank_accounts", {"bank": "cbe", "account_number": "1000123456789"}, headers=bob.h).json()[
            "error"
        ]["code"]
        == "BANK_ACCOUNT_EXISTS"
    )
    w = client.post("/v1/bank_accounts", {"bank": "telebirr", "account_number": "0911223344"}, headers=bob.h).json()
    assert not w["is_default"]
    assert client.get("/v1/bank_accounts", headers=sk(shop)).status_code == 401  # API keys can't add destinations
    n = Notification.objects.filter(user_id=bob.id, title="New payout account added")
    assert n.count() == 2
    client.post(f"/v1/bank_accounts/{w['id']}", headers=bob.h)
    client.delete(f"/v1/bank_accounts/{w['id']}", headers=bob.h)
    items = client.get("/v1/bank_accounts", headers=bob.h).json()["items"]
    assert [i["bank"] for i in items] == ["cbe"] and items[0]["is_default"]  # default moved back


def test_payout_in_transit_then_paid_with_fee(client: Api, bob: TestUser, shop: dict, sales: int) -> None:  # noqa: F811
    client.post("/v1/bank_accounts", {"bank": "cbe", "account_number": "1000123456789"}, headers=bob.h)
    hdr = {**sk(shop), "Idempotency-Key": "payout-key-0001"}
    small = client.post("/v1/payouts", {"amount": 400}, headers={**hdr, "Idempotency-Key": "payout-key-small"})
    assert small.json()["error"]["code"] == "PAYOUT_TOO_SMALL"
    r = client.post("/v1/payouts", {"amount": 100_000}, headers=hdr)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["status"] == "in_transit" and p["fee"] == 500 and p["net"] == 99_500 and p["number"].startswith("PO-")
    again = client.post("/v1/payouts", {"amount": 100_000}, headers=hdr).json()
    assert again["id"] == p["id"]  # same Idempotency-Key -> same payout
    assert mb(client, bob) == sales - 100_000
    assert reconcile.run()["ok"]
    assert services.poll_in_transit(min_age_seconds=0) == {"paid": 1, "returned": 0, "in_transit": 0}
    got = client.get(f"/v1/payouts/{p['id']}", headers=sk(shop)).json()
    assert got["status"] == "paid" and got["resolved_at"]
    assert mb(client, bob) == sales - 100_000
    assert reconcile.run()["ok"]


def test_returned_payout_restores_balance_and_fee(client: Api, bob: TestUser, shop: dict, sales: int) -> None:  # noqa: F811
    client.post("/v1/bank_accounts", {"bank": "awash", "account_number": "01320011119999"}, headers=bob.h)
    p = client.post(
        "/v1/payouts", {"amount": 50_000}, headers={**sk(shop), "Idempotency-Key": "payout-key-0002"}
    ).json()
    assert services.poll_in_transit(min_age_seconds=0)["returned"] == 1
    assert mb(client, bob) == sales
    got = BankPayout.objects.get(id=p["id"])
    assert got.status == "RETURNED" and "account closed" in got.failure_reason
    assert Notification.objects.filter(user_id=bob.id, kind="payout.returned").exists()
    services.poll_in_transit(min_age_seconds=0)
    assert mb(client, bob) == sales and reconcile.run()["ok"]


def test_declined_by_rail_moves_nothing_and_insufficient_balance(
    client: Api,
    bob: TestUser,
    shop: dict,  # noqa: F811
    sales: int,
) -> None:
    client.post("/v1/bank_accounts", {"bank": "cbe", "account_number": "1000123456789"}, headers=bob.h)

    class Down(rails.SandboxRail):
        def send(self, *a: Any, **k: Any) -> None:
            raise rails.RailDeclined("CBE is offline. Nothing was sent.")

    services.set_rail(Down())
    try:
        r = client.post("/v1/payouts", {"amount": 50_000}, headers={**sk(shop), "Idempotency-Key": "payout-key-0003"})
        assert r.status_code == 502 and BankPayout.objects.count() == 0 and mb(client, bob) == sales
    finally:
        services.set_rail(None)
    r = client.post("/v1/payouts", {"amount": sales + 1}, headers={**sk(shop), "Idempotency-Key": "payout-key-0004"})
    assert r.json()["error"]["code"] == "INSUFFICIENT_FUNDS"


def test_daily_schedule_pays_out_whole_balance_once(client: Api, bob: TestUser, shop: dict, sales: int) -> None:  # noqa: F811
    m = Merchant.objects.get(owner_id=bob.id)
    with pytest.raises(Exception):
        services.set_schedule(m, "DAILY")  # needs a bank account first
    client.post("/v1/bank_accounts", {"bank": "dashen", "account_number": "5012345678901"}, headers=bob.h)
    services.set_schedule(m, "DAILY", minimum=50_000)
    assert services.run_scheduled(date(2026, 12, 9)) == 1
    assert services.run_scheduled(date(2026, 12, 9)) == 0  # once a day
    assert mb(client, bob) == 0
    p = BankPayout.objects.get()
    assert p.automatic and p.amount == sales
    weekly = services.set_schedule(m, "WEEKLY", weekday=0)
    assert weekly.minimum_amount >= 501
    assert services.run_scheduled(date(2026, 12, 10)) == 0  # a Thursday


def test_http_rail_signs_and_reconciles(client: Api, bob: TestUser, shop: dict, sales: int) -> None:  # noqa: F811
    sent: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        body = req.content if req.method == "POST" else req.url.path.encode()
        sig = hmac.new(b"s3", req.headers["X-Timestamp"].encode() + b"." + body, hashlib.sha256).hexdigest()
        assert hmac.compare_digest(sig, req.headers["X-Signature"])
        if req.url.path == "/v1/accounts/resolve":
            return httpx.Response(200, json={"name": "KALDIS COFFEE PLC"})
        if req.url.path == "/v1/transfers":
            d = json.loads(req.content)
            sent[d["reference"]] = d
            return httpx.Response(202)
        return httpx.Response(200, json={"state": "paid"})

    services.set_rail(rails.HttpRail("https://rail.example", "k", "s3", transport=httpx.MockTransport(handler)))
    try:
        a = client.post("/v1/bank_accounts", {"bank": "boa", "account_number": "12345678"}, headers=bob.h).json()
        assert a["account_name"] == "KALDIS COFFEE PLC"
        p = client.post(
            "/v1/payouts", {"amount": 20_000}, headers={**sk(shop), "Idempotency-Key": "payout-key-0005"}
        ).json()
        assert sent[p["number"]]["amount"] == 19_500 and sent[p["number"]]["name"] == "KALDIS COFFEE PLC"
        assert services.poll_in_transit(min_age_seconds=0)["paid"] == 1
    finally:
        services.set_rail(None)
    assert User.objects.filter(id=bob.id).exists()


def test_dashboard_payouts_page_bank_flow(client: Api, alice: TestUser, sales: int) -> None:
    from django.test import Client

    from apps.accounts.phone import set_pin
    from tests.test_dashboard import web_login

    owner = User.objects.get(handle="bob")
    owner.phone = "+251912777777"
    set_pin(owner, "638291")
    owner.save()
    c = Client()
    web_login(c, phone="0912777777")
    c.post("/dashboard/mode/live")
    r = c.post(
        "/dashboard/payouts",
        {"action": "add_account", "bank": "telebirr", "account_number": "0911 22 33 44"},
        follow=True,
    )
    assert b"Bank account added" in r.content and b"checked with the bank" in r.content
    r = c.post("/dashboard/payouts", {"action": "bank", "amount": "250.00", "key": "dash-po-0001"}, follow=True)
    assert b"Bank payout on its way" in r.content and b"PO-" in r.content
    r = c.post(
        "/dashboard/payouts",
        {"action": "schedule", "interval": "WEEKLY", "weekday": "4", "minimum": "500"},
        follow=True,
    )
    assert b"Payout schedule saved" in r.content and b"every week" in r.content.lower()
    assert services.schedule_of(Merchant.objects.get(owner=owner)).minimum_amount == 50_000
