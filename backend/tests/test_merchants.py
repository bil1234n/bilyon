"""Merchant platform: business accounts, API keys, checkout (initialize/verify), push-to-pay, buy goods by
short code, fees, refunds, payouts, signed webhooks with retries, hosted checkout page."""
from __future__ import annotations

import json
import threading
from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.accounts import phone as phone_svc
from apps.merchants import webhooks
from apps.merchants.models import Payment, WebhookDelivery
from tests.conftest import Api, TestUser, balance, fund, step_up
from tests.softphone import SoftPhone  # noqa: I001


class Inbox:
    """Fake merchant server: records every webhook/callback; can be told to fail."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_next = 0
        self.lock = threading.Lock()

    def __call__(self, method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
                 ) -> tuple[int, str]:
        with self.lock:
            self.calls.append({"method": method, "url": url, "headers": headers, "body": body})
            if self.fail_next:
                self.fail_next -= 1
                return 500, "boom"
        return 200, "ok"

    def events(self) -> list[dict[str, Any]]:
        return [json.loads(c["body"]) for c in self.calls if c["method"] == "POST"]


@pytest.fixture
def inbox() -> Any:
    ib = Inbox()
    webhooks.set_transport(ib)
    yield ib
    webhooks.set_transport(None)


@pytest.fixture
def shop(client: Api, bob: TestUser) -> dict[str, Any]:
    """Bob runs "Bob's Coffee"; returns its dashboard, secret key and webhook secret."""
    r = client.post("/v1/merchants", {"name": "Bob's Coffee", "category": "food"}, headers=bob.h)
    assert r.status_code == 201, r.text
    keys = client.post("/v1/merchants/me/keys", {}, headers=bob.h).json()
    wh = client.post("/v1/merchants/me/webhooks", {"url": "https://shop.example/hooks"}, headers=bob.h).json()
    return {"dash": r.json(), "sk": keys["secret"]["key"], "whsec": wh["secret"],
            "code": r.json()["merchant"]["short_code"]}


def sk(shop: dict[str, Any], **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {shop['sk']}", **extra}


def pay_checkout(client: Api, user: TestUser, payment_id: str, key: str = "pay-key-0001") -> Any:
    path = f"/v1/pay/checkout/{payment_id}/confirm"
    r = client.post(path, headers=user.idem(key))
    if r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED":
        tok = step_up(client, user, r.json()["error"]["detail"]["intent"])
        r = client.post(path, headers={**user.idem(key), "X-Step-Up-Token": tok})
    return r


def test_checkout_initialize_pay_verify_fees_and_signed_webhooks(client: Api, alice: TestUser, bob: TestUser,
                                                                 shop: dict, inbox: Inbox) -> None:
    assert len(shop["code"]) == 6 and shop["dash"]["merchant"]["fee_bps"] == 150
    fund(client, alice, "ETB", 100_000)
    r = client.post("/v1/checkout/initialize", {
        "amount": 25_000, "currency": "ETB", "tx_ref": "order-1001", "title": "2x Macchiato",
        "callback_url": "https://shop.example/cb", "return_url": "https://shop.example/thanks"}, headers=sk(shop))
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["status"] == "pending" and p["checkout_url"].endswith(p["id"]) and p["deep_link"].startswith("bilyon://")
    dup = client.post("/v1/checkout/initialize", {"amount": 1, "currency": "ETB", "tx_ref": "order-1001"},
                      headers=sk(shop))
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "DUPLICATE_TX_REF"

    # Customer views and pays it in the app.
    view = client.get(f"/v1/pay/checkout/{p['id']}", headers=alice.h).json()
    assert view["merchant"]["name"] == "Bob's Coffee" and view["amount"] == 25_000
    r = pay_checkout(client, alice, p["id"])
    assert r.status_code == 200 and r.json()["status"] == "succeeded", r.text
    again = pay_checkout(client, alice, p["id"])  # retried request -> same answer, no second charge
    assert again.json()["ref_id"] == r.json()["ref_id"]

    v = client.get("/v1/checkout/verify/order-1001", headers=sk(shop)).json()
    assert v["status"] == "succeeded" and v["fee"] == 375 and v["net"] == 24_625
    assert balance(client, alice, "ETB") == 75_000
    assert balance(client, bob, "ETB", "MERCHANT_BALANCE") == 24_625

    webhooks.deliver_due()
    posts = [c for c in inbox.calls if c["method"] == "POST"]
    gets = [c for c in inbox.calls if c["method"] == "GET"]
    assert len(posts) == 1 and len(gets) == 1
    sig = posts[0]["headers"]["Bilyon-Signature"]
    assert webhooks.verify_signature(shop["whsec"], posts[0]["body"], sig)
    assert not webhooks.verify_signature("whsec_wrong", posts[0]["body"], sig)
    assert not webhooks.verify_signature(shop["whsec"], posts[0]["body"] + b" ", sig)  # tampered body
    ev = inbox.events()[0]
    assert ev["type"] == "payment.succeeded" and ev["data"]["tx_ref"] == "order-1001"
    assert gets[0]["url"].startswith("https://shop.example/cb?trx_ref=order-1001&ref_id=BL")
    assert "status=succeeded" in gets[0]["url"]

    # The customer's history shows the business, not the owner's personal handle.
    item = client.get("/v1/transactions", headers=alice.h).json()["items"][0]
    assert item["kind"] == "MERCHANT_PAYMENT" and item["counterparty"]["display_name"] == "Bob's Coffee"
    assert item["counterparty"]["merchant"] is True


def test_push_to_pay_prompt_approve_and_decline(client: Api, bob: TestUser, shop: dict, inbox: Inbox) -> None:
    phone_svc.set_sms_sender(lambda *_: None)
    meron = SoftPhone("0911111111", device_id="meron-phone")
    try:
        meron.signup("meron", "640281")
    finally:
        phone_svc.set_sms_sender(None)
    meron.fund("ETB", 50_000)
    for ref in ("push-1", "push-2"):
        assert client.post("/v1/checkout/initialize", {"amount": 3_000, "currency": "ETB", "tx_ref": ref},
                           headers=sk(shop)).status_code == 201
    r = client.post("/v1/checkout/push-1/push", {"phone_number": "0911111111"}, headers=sk(shop))
    assert r.status_code == 200 and r.json()["channel"] == "push", r.text
    unknown = client.post("/v1/checkout/push-2/push", {"phone_number": "0999999999"}, headers=sk(shop))
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "CUSTOMER_NOT_FOUND"
    assert client.post("/v1/checkout/push-2/push", {"phone_number": "0911111111"}, headers=sk(shop)).status_code == 200
    prompts = meron.get("/v1/pay/prompts").json()["items"]
    assert {p["tx_ref"] for p in prompts} == {"push-1", "push-2"}

    # Approve the first with the PIN (always_confirm: even 30 ETB needs it), decline the second.
    pid = next(p["id"] for p in prompts if p["tx_ref"] == "push-1")
    path = f"/v1/pay/checkout/{pid}/confirm"
    assert meron.post(path, None, meron.idem("meron-pay-1")).json()["error"]["code"] == "STEP_UP_REQUIRED"
    r = meron.confirmed("POST", path, {}, meron.idem("meron-pay-1"), pin="640281")
    assert r.status_code == 200 and r.json()["status"] == "succeeded", r.text
    other = next(p["id"] for p in prompts if p["tx_ref"] == "push-2")
    assert meron.post(f"/v1/pay/checkout/{other}/decline").json()["status"] == "failed"
    assert client.get("/v1/checkout/verify/push-2", headers=sk(shop)).json()["failure_reason"] == "customer_declined"
    webhooks.deliver_due()
    assert [e["type"] for e in inbox.events()] == ["payment.succeeded", "payment.failed"]


def test_buy_goods_by_short_code_is_idempotent(client: Api, alice: TestUser, bob: TestUser, shop: dict) -> None:
    fund(client, alice, "ETB", 100_000)
    assert client.get(f"/v1/merchants/lookup/{shop['code']}", headers=alice.h).json()["name"] == "Bob's Coffee"
    assert client.get("/v1/merchants/lookup/000000", headers=alice.h).status_code == 404
    body = {"short_code": shop["code"], "amount": 8_000, "currency": "ETB", "reference": "Table 4"}
    for _ in range(2):  # retry with the same Idempotency-Key -> one payment
        r = client.post("/v1/pay/merchant", body, headers=alice.idem("buy-goods-0001"))
        assert r.status_code == 200 and r.json()["status"] == "succeeded", r.text
    assert balance(client, alice, "ETB") == 92_000
    assert Payment.objects.filter(channel="BUY_GOODS").count() == 1
    own = client.post("/v1/pay/merchant", body, headers=bob.idem())
    assert own.json()["error"]["code"] == "PAY_SELF"


def test_refunds_partial_full_and_bounds(client: Api, alice: TestUser, bob: TestUser, shop: dict, inbox: Inbox
                                         ) -> None:
    fund(client, alice, "ETB", 100_000)
    p = client.post("/v1/checkout/initialize", {"amount": 10_000, "currency": "ETB", "tx_ref": "ref-r1"},
                    headers=sk(shop)).json()
    assert client.post("/v1/refunds", {"tx_ref": "ref-r1"}, headers=sk(shop, **{"Idempotency-Key": "refund-000"})
                       ).json()["error"]["code"] == "NOT_REFUNDABLE"
    pay_checkout(client, alice, p["id"])
    r = client.post("/v1/refunds", {"tx_ref": "ref-r1", "amount": 4_000, "reason": "Out of milk"},
                    headers=sk(shop, **{"Idempotency-Key": "refund-001"}))
    assert r.status_code == 201, r.text
    r2 = client.post("/v1/refunds", {"tx_ref": "ref-r1", "amount": 4_000, "reason": "Out of milk"},
                     headers=sk(shop, **{"Idempotency-Key": "refund-001"}))
    assert r2.json()["id"] == r.json()["id"] and r2.json()["idempotent_replay"]  # no double refund
    too_much = client.post("/v1/refunds", {"tx_ref": "ref-r1", "amount": 6_001},
                           headers=sk(shop, **{"Idempotency-Key": "refund-002"}))
    assert too_much.json()["error"]["code"] == "INVALID_REFUND_AMOUNT"
    assert too_much.json()["error"]["detail"]["refundable"] == 6_000
    # The fee is not returned, so the balance (9,850 - 4,000) can't cover the last 6,000 yet ...
    short = client.post("/v1/refunds", {"tx_ref": "ref-r1"}, headers=bob.idem("refund-003"))
    assert short.status_code == 422 and short.json()["error"]["code"] == "INSUFFICIENT_FUNDS"
    # ... until another sale comes in; then the owner's app session refunds the rest.
    p2 = client.post("/v1/checkout/initialize", {"amount": 1_000, "currency": "ETB", "tx_ref": "ref-r2"},
                     headers=sk(shop)).json()
    pay_checkout(client, alice, p2["id"], key="pay-key-0002")
    rest = client.post("/v1/refunds", {"tx_ref": "ref-r1"}, headers=bob.idem("refund-004"))
    assert rest.status_code == 201 and rest.json()["amount"] == 6_000
    assert balance(client, alice, "ETB") == 99_000
    assert balance(client, bob, "ETB", "MERCHANT_BALANCE") == 9_850 + 985 - 10_000
    v = client.get("/v1/checkout/verify/ref-r1", headers=sk(shop)).json()
    assert v["amount_refunded"] == 10_000 and v["refundable"] == 0


def test_refund_cannot_overdraw_merchant_balance(client: Api, alice: TestUser, bob: TestUser, shop: dict) -> None:
    fund(client, alice, "ETB", 100_000)
    p = client.post("/v1/checkout/initialize", {"amount": 10_000, "currency": "ETB", "tx_ref": "od-1"},
                    headers=sk(shop)).json()
    pay_checkout(client, alice, p["id"])
    assert client.post("/v1/merchants/me/payouts", {"amount": 9_850, "currency": "ETB"},
                       headers=bob.idem("payout-0001")).status_code == 200
    r = client.post("/v1/refunds", {"tx_ref": "od-1"}, headers=sk(shop, **{"Idempotency-Key": "refund-od1"}))
    assert r.status_code == 422 and r.json()["error"]["code"] == "INSUFFICIENT_FUNDS"
    assert balance(client, bob, "ETB") == 9_850


def test_webhook_retries_with_backoff_then_manual_retry(client: Api, alice: TestUser, bob: TestUser, shop: dict,
                                                        inbox: Inbox) -> None:
    fund(client, alice, "ETB", 10_000)
    p = client.post("/v1/checkout/initialize", {"amount": 1_000, "currency": "ETB", "tx_ref": "wh-1"},
                    headers=sk(shop)).json()
    pay_checkout(client, alice, p["id"])
    inbox.fail_next = 100
    for _ in range(webhooks.MAX_ATTEMPTS):
        webhooks.deliver_due()
        WebhookDelivery.objects.filter(status="PENDING").update(next_attempt_at=timezone.now())
    d = WebhookDelivery.objects.get(kind="WEBHOOK")
    assert d.status == "FAILED" and d.attempts == webhooks.MAX_ATTEMPTS and d.last_status_code == 500
    listed = client.get("/v1/merchants/me/deliveries", headers=bob.h).json()["items"]
    assert listed[0]["status"] == "failed"
    inbox.fail_next = 0
    r = client.post(f"/v1/merchants/me/deliveries/{d.id}/retry", headers=bob.h).json()
    assert r["status"] == "succeeded"


def test_backoff_schedule_is_exponential(client: Api, alice: TestUser, shop: dict, inbox: Inbox) -> None:
    fund(client, alice, "ETB", 10_000)
    p = client.post("/v1/checkout/initialize", {"amount": 1_000, "currency": "ETB", "tx_ref": "bo-1"},
                    headers=sk(shop)).json()
    pay_checkout(client, alice, p["id"])
    inbox.fail_next = 1
    webhooks.deliver_due()
    d = WebhookDelivery.objects.get(kind="WEBHOOK")
    assert 55 <= (d.next_attempt_at - timezone.now()).total_seconds() <= 61


def test_api_key_scope_revocation_and_owner_only_routes(client: Api, alice: TestUser, bob: TestUser,
                                                        shop: dict) -> None:
    assert client.get("/v1/payments", headers={"Authorization": "Bearer bsk_nope"}).status_code == 401
    # A secret key cannot mint more keys or webhooks (owner session only).
    assert client.post("/v1/merchants/me/keys", {}, headers=sk(shop)).status_code == 401
    # Customers without a business can't use merchant routes.
    assert client.get("/v1/payments", headers=alice.h).json()["error"]["code"] == "NOT_A_MERCHANT"
    keys = client.get("/v1/merchants/me/keys", headers=bob.h).json()["items"]
    secret = next(k for k in keys if k["kind"] == "secret")
    assert "key" not in secret and secret["prefix"].startswith("bsk_")
    assert client.c.delete(f"/v1/merchants/me/keys/{secret['id']}", headers=bob.h).status_code == 204
    r = client.get("/v1/payments", headers=sk(shop))
    assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_API_KEY"


def test_expiry_cancel_and_hosted_page(client: Api, alice: TestUser, shop: dict, inbox: Inbox) -> None:
    p = client.post("/v1/checkout/initialize", {"amount": 5_000, "currency": "ETB", "tx_ref": "exp-1",
                                                "title": "Gift card", "callback_url": "https://shop.example/cb"},
                    headers=sk(shop)).json()
    page = client.c.get(f"/checkout/{p['id']}")
    html = page.content.decode()
    assert page.status_code == 200 and "Bob&#x27;s Coffee" in html and ">50<span class=\"ct\">.00" in html and "<svg" in html
    assert "frame-ancestors 'none'" in page["Content-Security-Policy"]
    assert client.c.get("/checkout/00000000-0000-0000-0000-000000000000").status_code == 404
    pub = client.get(f"/v1/public/checkout/{p['id']}").json()
    assert pub["status"] == "pending" and "tx_ref" not in pub
    Payment.objects.filter(id=p["id"]).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert client.get(f"/v1/public/checkout/{p['id']}").json()["status"] == "expired"
    r = pay_checkout(client, alice, p["id"])
    assert r.json()["error"]["code"] == "PAYMENT_NOT_PENDING"
    p2 = client.post("/v1/checkout/initialize", {"amount": 5_000, "currency": "ETB", "tx_ref": "can-1"},
                     headers=sk(shop)).json()
    assert client.post("/v1/checkout/can-1/cancel", headers=sk(shop)).json()["status"] == "cancelled"
    assert pay_checkout(client, alice, p2["id"]).json()["error"]["code"] == "PAYMENT_NOT_PENDING"
    webhooks.deliver_due()
    assert {e["type"] for e in inbox.events()} == {"payment.expired", "payment.cancelled"}


def test_dashboard_stats_payout_and_live_event(client: Api, alice: TestUser, bob: TestUser, shop: dict) -> None:
    fund(client, alice, "ETB", 100_000)
    for i, amt in enumerate((10_000, 20_000)):
        p = client.post("/v1/checkout/initialize", {"amount": amt, "currency": "ETB", "tx_ref": f"d-{i}"},
                        headers=sk(shop)).json()
        pay_checkout(client, alice, p["id"], key=f"dash-pay-{i:04d}")
    d = client.get("/v1/merchants/me", headers=bob.h).json()
    assert d["today"] == {"count": 2, "volume": 30_000, "fees": 450} and d["currency"] == "ETB"
    assert d["last_7_days"][-1]["volume"] == 30_000 and len(d["last_7_days"]) == 7
    assert d["balances"] == [{"currency": "ETB", "balance": 29_550}] and d["customers_7d"] == 1
    r = client.post("/v1/merchants/me/payouts", {"amount": 29_550, "currency": "ETB"},
                    headers=bob.idem("payout-dash1"))
    assert r.json()["balance"] == 0 and balance(client, bob, "ETB") == 29_550
    listed = client.get("/v1/payments", headers=bob.h, params={"q": "alice"}).json()["items"]
    assert len(listed) == 2 and listed[0]["customer"]["handle"] == "alice"


def test_concurrent_confirms_charge_once(client: Api, alice: TestUser, shop: dict) -> None:
    fund(client, alice, "ETB", 100_000)
    p = client.post("/v1/checkout/initialize", {"amount": 10_000, "currency": "ETB", "tx_ref": "race-1"},
                    headers=sk(shop)).json()
    from apps.accounts.models import User
    from apps.merchants import services

    user = User.objects.get(id=alice.id)
    results: list[str] = []

    def go(k: str) -> None:
        from django.db import connection

        try:
            services.confirm(user, p["id"], k)
            results.append("ok")
        except Exception as exc:  # noqa: BLE001
            results.append(type(exc).__name__)
        finally:
            connection.close()

    ts = [threading.Thread(target=go, args=(f"race-key-{i}",)) for i in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert results.count("ok") == 4  # same customer: later ones see SUCCEEDED and return it
    assert balance(client, alice, "ETB") == 90_000
