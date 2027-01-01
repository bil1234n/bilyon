"""Bill provider outcomes: unknown results stay PENDING (money held), reconcile to success or an automatic refund;
the signed HTTP aggregator adapter; ops refund of payments the provider never confirmed."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import httpx
import pytest

from apps.accounts.models import User
from apps.bills import services
from apps.bills.models import BillPayment
from apps.bills.providers import HttpAggregatorAdapter
from apps.compliance.models import AuditLog
from apps.notifications.models import Notification
from tests.conftest import Api, TestUser, balance, fund
from tests.test_bills_notifications import pay_bill

AIRTIME = "ethio_airtime"


def test_timeout_then_reconciles_to_success(client: Api, alice: TestUser) -> None:
    fund(client, alice, "ETB", 100_000)
    r = pay_bill(
        client, alice, {"biller": "eeu_prepaid", "account_number": "12345678888", "amount": 20_000}, "bill-pend-0001"
    )
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "pending" and r.json()["token"] is None
    assert balance(client, alice, "ETB") == 80_000  # held while the provider decides
    assert services.reconcile_pending(min_age_seconds=0) == {"succeeded": 1, "refunded": 0, "pending": 0}
    bill = client.get("/v1/bills", headers=alice.h).json()["items"][0]
    assert bill["status"] == "succeeded" and len(bill["token"].replace(" ", "")) == 20
    # retrying the original request now shows the settled payment, never a second charge
    again = pay_bill(
        client, alice, {"biller": "eeu_prepaid", "account_number": "12345678888", "amount": 20_000}, "bill-pend-0001"
    )
    assert again.status_code == 201 and again.json()["status"] == "succeeded" and again.json()["idempotent_replay"]
    assert balance(client, alice, "ETB") == 80_000
    assert services.reconcile_pending(min_age_seconds=0) == {"succeeded": 0, "refunded": 0, "pending": 0}


def test_timeout_then_provider_fails_refunds_automatically(client: Api, alice: TestUser) -> None:
    fund(client, alice, "ETB", 100_000)
    r = pay_bill(client, alice, {"biller": AIRTIME, "account_number": "0911447777", "amount": 10_000}, "bill-pend-0002")
    assert r.status_code == 202
    assert balance(client, alice, "ETB") == 90_000
    assert services.reconcile_pending(min_age_seconds=0)["refunded"] == 1
    assert balance(client, alice, "ETB") == 100_000
    bill = client.get("/v1/bills", headers=alice.h).json()["items"][0]
    assert bill["status"] == "refunded" and bill["refund_entry_id"] and "rejected" in bill["failure_reason"]
    kinds = [t["kind"] for t in client.get("/v1/transactions", headers=alice.h).json()["items"][:2]]
    assert kinds == ["BILL_REFUND", "BILL_PAYMENT"]
    u = User.objects.get(id=alice.id)
    assert Notification.objects.filter(user=u, kind="bill.refunded").exists()
    services.reconcile_pending(min_age_seconds=0)  # running again never refunds twice
    assert balance(client, alice, "ETB") == 100_000


def test_ops_can_refund_a_stuck_payment(client: Api, alice: TestUser, settings: Any) -> None:
    fund(client, alice, "ETB", 100_000)

    class Stuck(services.SandboxAdapter):
        def status(self, *a: Any, **k: Any) -> dict[str, Any]:
            return {"state": "pending"}

    services.set_adapter(Stuck())
    try:
        pay_bill(client, alice, {"biller": AIRTIME, "account_number": "0911448888", "amount": 5_000}, "bill-pend-0003")
        assert services.reconcile_pending(min_age_seconds=0)["pending"] == 1
        settings.BILYON = {**settings.BILYON, "BILLS_PENDING_REVIEW_HOURS": 0}
        stuck = list(services.needs_review())
        assert len(stuck) == 1 and stuck[0].status_checks == 1
        staff = User.objects.create(handle="opsbills", display_name="Ops", is_staff=True)
        with pytest.raises(Exception):
            services.staff_refund(User.objects.get(id=alice.id), stuck[0].id, "not staff")
        services.staff_refund(staff, stuck[0].id, "Provider confirmed by email it never arrived")
        assert balance(client, alice, "ETB") == 100_000
        assert AuditLog.objects.filter(action="bill.refund", target_id=str(stuck[0].id)).exists()
    finally:
        services.set_adapter(None)


class FakeAggregator:
    """A provider speaking the HttpAggregatorAdapter protocol, verifying every signature."""

    def __init__(self, secret: str) -> None:
        self.secret = secret.encode()
        self.paid: dict[str, dict[str, Any]] = {}
        self.mode = "ok"

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = req.content if req.method == "POST" else req.url.path.encode()
        want = hmac.new(self.secret, req.headers["X-Timestamp"].encode() + b"." + body, hashlib.sha256).hexdigest()
        if req.headers.get("Authorization") != "Bearer key_123" or not hmac.compare_digest(
            want, req.headers["X-Signature"]
        ):
            return httpx.Response(401, json={"message": "bad signature"})
        if req.url.path == "/v1/lookup":
            d = json.loads(req.content)
            if d["account"].endswith("0000"):
                return httpx.Response(404)
            return httpx.Response(200, json={"account_name": "Hanna Girma", "internal": "dropped"})
        if req.url.path == "/v1/payments":
            d = json.loads(req.content)
            if self.mode == "decline":
                return httpx.Response(422, json={"message": "Meter is blocked"})
            self.paid[d["reference"]] = d  # provider records it, then...
            if self.mode == "timeout":
                raise httpx.ReadTimeout("slow")  # ...the answer is lost on the way back
            return httpx.Response(200, json={"receipt_no": "AGG-1", "token": "1111 2222 3333 4444 5555"})
        ref = req.url.path.rsplit("/", 1)[-1]
        if ref not in self.paid:
            return httpx.Response(404)
        return httpx.Response(200, json={"state": "succeeded", "receipt_no": "AGG-2", "units": "9.5 kWh"})


def test_http_adapter_signed_requests_decline_and_lost_response(client: Api, alice: TestUser) -> None:
    fake = FakeAggregator("shh")
    services.set_adapter(
        HttpAggregatorAdapter("https://agg.example", "key_123", "shh", transport=httpx.MockTransport(fake))
    )
    try:
        fund(client, alice, "ETB", 100_000)
        lk = client.post(
            "/v1/bills/lookup", {"biller": "eeu_prepaid", "account_number": "12345678901"}, headers=alice.h
        ).json()
        assert lk["account_name"] == "Hanna Girma" and "internal" not in lk
        body = {"biller": "eeu_prepaid", "account_number": "12345678901", "amount": 10_000}
        assert pay_bill(client, alice, body, "bill-http-0001").json()["token"] == "1111 2222 3333 4444 5555"
        fake.mode = "decline"
        r = pay_bill(client, alice, body, "bill-http-0002")
        assert r.status_code == 502 and r.json()["error"]["message"] == "Meter is blocked"
        assert balance(client, alice, "ETB") == 90_000  # declined: not charged
        fake.mode = "timeout"
        assert pay_bill(client, alice, body, "bill-http-0003").json()["status"] == "pending"
        assert services.reconcile_pending(min_age_seconds=0)["succeeded"] == 1
        assert BillPayment.objects.filter(receipt_no="AGG-2", units="9.5 kWh").count() == 1
        assert balance(client, alice, "ETB") == 80_000
    finally:
        services.set_adapter(None)


def test_http_adapter_refuses_without_credentials() -> None:
    with pytest.raises(RuntimeError):
        HttpAggregatorAdapter("", "", "")
