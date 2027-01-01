"""Bills & airtime, notification inbox + SMS receipts, monthly statements."""

from __future__ import annotations

from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts import phone as phone_svc
from apps.accounts.models import User
from apps.notifications.models import Notification
from tests.conftest import Api, TestUser, balance, fund, step_up


@pytest.fixture
def sms() -> Any:
    out: list[tuple[str, str]] = []
    phone_svc.set_sms_sender(lambda to, msg: out.append((to, msg)))
    yield out
    phone_svc.set_sms_sender(None)


def pay_bill(client: Api, u: TestUser, body: dict[str, Any], key: str) -> Any:
    r = client.post("/v1/bills", body, headers=u.idem(key))
    if r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED":
        tok = step_up(client, u, r.json()["error"]["detail"]["intent"])
        r = client.post("/v1/bills", body, headers={**u.idem(key), "X-Step-Up-Token": tok})
    return r


def test_catalog_lookup_and_validation(client: Api, alice: TestUser) -> None:
    items = client.get("/v1/billers", headers=alice.h).json()["items"]
    assert {"eeu_prepaid", "aawsa", "ethio_airtime", "safaricom_airtime", "dstv"} <= {b["code"] for b in items}
    assert (
        client.post("/v1/bills/lookup", {"biller": "eeu_prepaid", "account_number": "123"}, headers=alice.h).json()[
            "error"
        ]["code"]
        == "BILL_ACCOUNT_INVALID"
    )
    assert (
        client.post("/v1/bills/lookup", {"biller": "aawsa", "account_number": "12340000"}, headers=alice.h).json()[
            "error"
        ]["code"]
        == "BILL_ACCOUNT_NOT_FOUND"
    )
    w = client.post("/v1/bills/lookup", {"biller": "aawsa", "account_number": "12345678"}, headers=alice.h).json()
    assert w["account_name"] and w["amount_due"] > 0
    assert (
        client.post("/v1/bills/lookup", {"biller": "aawsa", "account_number": "12345678"}, headers=alice.h).json() == w
    )  # deterministic


def test_prepaid_electricity_token_and_idempotency(client: Api, alice: TestUser) -> None:
    fund(client, alice, "ETB", 100_000)
    body = {"biller": "eeu_prepaid", "account_number": "1234 5678 901", "amount": 25_000, "save_as": "Home"}
    r = pay_bill(client, alice, body, "bill-eeu-0001")
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["status"] == "succeeded" and len(b["token"].replace(" ", "")) == 20 and b["units"].endswith("kWh")
    again = pay_bill(client, alice, body, "bill-eeu-0001")
    assert again.json()["receipt_no"] == b["receipt_no"]  # no second charge
    assert balance(client, alice, "ETB") == 75_000
    saved = client.get("/v1/bills/saved", headers=alice.h).json()["items"]
    assert saved[0]["nickname"] == "Home" and saved[0]["account_number"] == "12345678901"
    hist = client.get("/v1/transactions", headers=alice.h).json()["items"][0]
    assert hist["kind"] == "BILL_PAYMENT" and hist["counterparty"]["display_name"].startswith("Ethiopian Electric")


def test_postpaid_needs_exact_amount_and_provider_failure_charges_nothing(client: Api, alice: TestUser) -> None:
    fund(client, alice, "ETB", 500_000)
    due = client.post("/v1/bills/lookup", {"biller": "aawsa", "account_number": "12345678"}, headers=alice.h).json()[
        "amount_due"
    ]
    r = pay_bill(client, alice, {"biller": "aawsa", "account_number": "12345678", "amount": due + 1}, "bill-w-0001")
    assert r.json()["error"]["code"] == "BILL_AMOUNT_MISMATCH" and r.json()["error"]["detail"]["amount_due"] == due
    assert (
        pay_bill(
            client, alice, {"biller": "aawsa", "account_number": "12345678", "amount": due}, "bill-w-0002"
        ).status_code
        == 201
    )
    before = balance(client, alice, "ETB")
    r = pay_bill(
        client, alice, {"biller": "ethio_airtime", "account_number": "0911119999", "amount": 5_000}, "bill-air-fail"
    )
    assert r.status_code == 502 and r.json()["error"]["code"] == "BILLER_UNAVAILABLE"
    assert balance(client, alice, "ETB") == before  # provider refused -> nothing debited


def test_airtime_goes_through_limits_and_inbox_and_sms_receipts(
    client: Api, alice: TestUser, bob: TestUser, sms: list
) -> None:
    User.objects.filter(id=alice.id).update(phone="+251911555666")
    assert client.patch_json("/v1/me", {"sms_receipts": True}, alice.h).json()["user"]["sms_receipts"] is True
    fund(client, alice, "ETB", 50_000)
    fund(client, bob, "ETB", 10_000)
    r = pay_bill(
        client, alice, {"biller": "ethio_airtime", "account_number": "0911555666", "amount": 2_500}, "airtime-0001"
    )
    assert r.status_code == 201
    client.post("/v1/transfers", {"to_handle": "alice", "amount": 700, "currency": "ETB"}, headers=bob.idem())
    inbox = client.get("/v1/notifications", headers=alice.h).json()
    titles = [n["title"] for n in inbox["items"]]
    assert any("airtime" in t.lower() for t in titles) and any("You received 7.00 birr" in t for t in titles)
    assert inbox["unread"] >= 2
    assert any("You received 7.00 birr" in m for _, m in sms) and all(to == "+251911555666" for to, _ in sms)
    first = inbox["items"][0]["id"]
    assert client.post("/v1/notifications/read", {"ids": [first]}, headers=alice.h).json()["marked"] == 1
    assert client.post("/v1/notifications/read", {}, headers=alice.h).json()["marked"] == inbox["unread"] - 1
    assert client.get("/v1/notifications?unread=1", headers=alice.h).json()["items"] == []
    assert not Notification.objects.filter(user_id=bob.id, kind="transaction.posted").exists()  # bob only sent


def test_monthly_statement_pdf_and_csv_reconcile(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, alice, "ETB", 100_000)
    pay_bill(
        client, alice, {"biller": "ethio_airtime", "account_number": "0911222333", "amount": 5_000}, "stmt-airtime-1"
    )
    month = timezone.now().strftime("%Y-%m")
    bad = client.post("/v1/statements", {"month": "2999-01"}, headers=alice.h)
    assert bad.json()["error"]["code"] == "INVALID_MONTH"
    link = client.post("/v1/statements", {"month": month, "currency": "ETB", "format": "csv"}, headers=alice.h).json()
    assert link["expires_in"] == 300
    path = link["url"].split("testserver")[-1]
    csv = Client().get(path)
    lines = csv.content.decode().strip().splitlines()
    assert lines[0].startswith("date,type") and "Opening balance" in lines[1] and "Closing balance" in lines[-1]
    assert lines[-1].endswith("950.00,ETB")  # 1,000 - 50 airtime
    pdf_link = client.post("/v1/statements", {"month": month, "currency": "ETB"}, headers=alice.h).json()["url"]
    pdf = Client().get(pdf_link.split("testserver")[-1])
    assert pdf.status_code == 200 and pdf["Content-Type"] == "application/pdf" and pdf.content[:5] == b"%PDF-"
    assert Client().get("/v1/statements/download?token=forged").status_code == 410
