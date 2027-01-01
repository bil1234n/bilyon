"""telebirr, M-PESA and cards on the checkout page: nothing counts as paid until the provider confirms the right amount,
money that can't be kept goes back, and refunds return the way the money came. The real connectors are run against fake
provider servers that check what we send."""
from __future__ import annotations

import base64
import json
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.conf import settings
from django.test import Client
from django.utils import timezone

from apps.ledger import reconcile
from apps.merchants.models import Merchant, Payment
from apps.methods import services
from apps.methods.connectors.cards import Cards
from apps.methods.connectors.mpesa import Mpesa
from apps.methods.connectors.telebirr import Telebirr
from apps.methods.models import PaymentAttempt
from tests.conftest import Api, TestUser, balance, fund
from tests.test_merchants import Inbox, inbox, pay_checkout, shop, sk  # noqa: F401 (fixtures)

PHONE = "0711223344"


def new_payment(client: Api, shop: dict, amount: int = 50_000, **more: Any) -> dict:  # noqa: F811
    r = client.post("/v1/checkout/initialize", {"amount": amount, "currency": "ETB", **more}, headers=sk(shop))
    assert r.status_code == 201, r.text
    return r.json()


def pay_with(client: Api, pid: str, method: str, phone: str = "") -> Any:
    return client.post(f"/v1/public/checkout/{pid}/pay", {"method": method, "phone_number": phone})


def public(client: Api, pid: str) -> dict:
    PaymentAttempt.objects.filter(payment_id=pid, status="WAITING").update(
        next_check_at=timezone.now() - timedelta(seconds=1))
    return client.get(f"/v1/public/checkout/{pid}").json()


def test_telebirr_sandbox_pays_the_business_less_the_methods_fee(client: Api, bob: TestUser, shop: dict,  # noqa: F811
                                                                 inbox: Inbox) -> None:  # noqa: F811
    p = new_payment(client, shop, tx_ref="t-1")
    page = client.get(f"/v1/public/checkout/{p['id']}").json()
    assert [m["code"] for m in page["methods"]] == ["telebirr", "mpesa", "card"]
    a = pay_with(client, p["id"], "telebirr").json()["attempt"]
    assert a["action"]["type"] == "redirect"
    path = urlsplit(a["action"]["url"]).path
    assert b"No money moves" in client.c.get(path).content
    assert public(client, p["id"])["status"] == "pending"  # opening the page proves nothing
    assert client.c.post(path, {"outcome": "pay"}).status_code == 302
    v = client.get("/v1/checkout/verify/t-1", headers=sk(shop)).json()
    assert (v["status"], v["method"], v["fee"], v["net"]) == ("succeeded", "telebirr", 1250, 48_750)
    assert v["payer"] == "0911...67" and v["customer"] is None
    assert balance(client, bob, "ETB", "MERCHANT_BALANCE") == 48_750
    assert public(client, p["id"])["methods"] == []
    from apps.merchants import webhooks

    webhooks.deliver_due()
    assert [e["type"] for e in inbox.events()] == ["payment.succeeded"]
    assert reconcile.run()["ok"]


def test_mpesa_asks_the_phone_and_says_why_it_failed(client: Api, shop: dict) -> None:  # noqa: F811
    p = new_payment(client, shop)
    assert pay_with(client, p["id"], "mpesa", "0911223344").json()["error"]["code"] == "WRONG_NETWORK"
    a = pay_with(client, p["id"], "mpesa", "0711223342").json()["attempt"]
    assert a["action"] == {"type": "phone", "phone": "0711...42"}
    assert public(client, p["id"])["attempt"]["status"] == "waiting"  # they need a moment to type the PIN
    PaymentAttempt.objects.update(created_at=timezone.now() - timedelta(seconds=10))
    d = public(client, p["id"])
    assert d["status"] == "pending" and "enough money" in d["attempt"]["reason"]
    pay_with(client, p["id"], "mpesa", PHONE)  # another number, same payment
    PaymentAttempt.objects.filter(status="WAITING").update(created_at=timezone.now() - timedelta(seconds=10))
    assert public(client, p["id"])["status"] == "succeeded"


def test_sending_it_to_a_phone_first_does_not_block_the_others(client: Api, alice: TestUser, shop: dict) -> None:  # noqa: F811
    from apps.accounts.models import User

    User.objects.filter(id=alice.id).update(phone="+251911000001")
    p = new_payment(client, shop, tx_ref="both")
    path = f"/v1/public/checkout/{p['id']}/push"
    known, unknown = client.post(path, {"phone_number": "0911000001"}), client.post(path, {"phone_number": "0999000999"})
    assert known.json() == unknown.json() and known.status_code == unknown.status_code == 200
    services.choose_sandbox_outcome(pay_with(client, p["id"], "telebirr").json()["attempt"]["id"], "pay")
    v = client.get("/v1/checkout/verify/both", headers=sk(shop)).json()
    assert v["status"] == "succeeded" and v["customer"] is None and v["channel"] == "checkout"
    assert client.get("/v1/pay/prompts", headers=alice.h).json()["items"] == []


def test_only_offered_where_it_makes_sense(client: Api, bob: TestUser, shop: dict) -> None:  # noqa: F811
    odd = new_payment(client, shop, 50_050)
    assert [m["code"] for m in client.get(f"/v1/public/checkout/{odd['id']}").json()["methods"]] == ["telebirr", "card"]
    assert pay_with(client, odd["id"], "mpesa", PHONE).json()["error"]["code"] == "METHOD_NOT_OFFERED"
    later = new_payment(client, shop, capture="manual")
    assert client.get(f"/v1/public/checkout/{later['id']}").json()["methods"] == []
    Merchant.objects.filter(owner_id=bob.id).update(methods_off=["card"])
    p = new_payment(client, shop)
    assert pay_with(client, p["id"], "card").json()["error"]["code"] == "METHOD_NOT_OFFERED"
    assert pay_with(client, p["id"], "paypal").status_code == 400


def test_paid_twice_sends_the_second_one_back(client: Api, alice: TestUser, bob: TestUser, shop: dict) -> None:  # noqa: F811
    fund(client, alice, "ETB", 100_000)
    p = new_payment(client, shop)
    a = pay_with(client, p["id"], "telebirr").json()["attempt"]
    assert pay_checkout(client, alice, p["id"]).status_code == 200  # and meanwhile they paid in the app
    before = balance(client, bob, "ETB", "MERCHANT_BALANCE")
    services.choose_sandbox_outcome(a["id"], "pay")
    row = PaymentAttempt.objects.get(id=a["id"])
    assert row.status == "RETURNED" and row.received == 50_000
    assert balance(client, bob, "ETB", "MERCHANT_BALANCE") == before
    assert reconcile.run()["ok"]


def test_money_that_arrives_after_the_page_expired_still_counts(client: Api, shop: dict) -> None:  # noqa: F811
    p = new_payment(client, shop, tx_ref="slow")
    a = pay_with(client, p["id"], "card").json()["attempt"]
    Payment.objects.filter(id=p["id"]).update(expires_at=timezone.now() - timedelta(minutes=1))
    assert client.get("/v1/checkout/verify/slow", headers=sk(shop)).json()["status"] == "pending"  # still typing
    PaymentAttempt.objects.update(created_at=timezone.now() - timedelta(minutes=20))
    assert client.get("/v1/checkout/verify/slow", headers=sk(shop)).json()["status"] == "expired"
    services.choose_sandbox_outcome(a["id"], "pay")
    assert client.get("/v1/checkout/verify/slow", headers=sk(shop)).json()["status"] == "succeeded"


def test_refund_goes_back_the_same_way_or_returns_to_the_business(client: Api, bob: TestUser, shop: dict) -> None:  # noqa: F811
    p = new_payment(client, shop, tx_ref="r-1")
    services.choose_sandbox_outcome(pay_with(client, p["id"], "telebirr").json()["attempt"]["id"], "pay")

    def refund(amount: int, key: str) -> dict:
        client.post("/v1/refunds", {"tx_ref": "r-1", "amount": amount}, headers=sk(shop, **{"Idempotency-Key": key}))
        return client.get("/v1/checkout/verify/r-1", headers=sk(shop)).json()

    assert refund(20_000, "ref-key-0001")["amount_refunded"] == 20_000
    assert balance(client, bob, "ETB", "MERCHANT_BALANCE") == 28_750
    assert refund(1_013, "ref-key-0002")["amount_refunded"] == 20_000  # the provider refused this one
    assert balance(client, bob, "ETB", "MERCHANT_BALANCE") == 28_750
    assert reconcile.run()["ok"]


def test_staff_give_back_what_a_provider_refuses_to(client: Api, alice: TestUser, shop: dict,  # noqa: F811
                                                    monkeypatch: Any) -> None:
    from apps.compliance.models import AuditLog
    from apps.methods.connectors.base import Refunded
    from apps.methods.connectors.sandbox import Sandbox
    from tests.test_compliance import _ops_login, staff

    fund(client, alice, "ETB", 100_000)
    p = new_payment(client, shop)
    a = pay_with(client, p["id"], "telebirr").json()["attempt"]
    pay_checkout(client, alice, p["id"])
    with monkeypatch.context() as m:
        m.setattr(Sandbox, "refund", lambda *_a, **_k: Refunded("declined", reason="Account closed"))
        services.choose_sandbox_outcome(a["id"], "pay")
        staff("opsm", "+251911990031")
        o = Client()
        _ops_login(o, "0911990031")
        html = o.get("/ops/outside").content.decode()
        assert "Account closed" in html and "500.00 ETB" in html
        assert b"still didn" in o.post("/ops/outside", {"id": a["id"], "action": "again"}, follow=True).content
    short = o.post("/ops/outside", {"id": a["id"], "action": "returned", "proof": "ok"}, follow=True)
    assert b"Write the number" in short.content
    o.post("/ops/outside", {"id": a["id"], "action": "returned", "proof": "CBE FT2412251188"})
    row = PaymentAttempt.objects.get(id=a["id"])
    assert row.status == "RETURNED" and "CBE FT2412251188" in row.reason
    assert AuditLog.objects.filter(action="outside.returned_by_hand", target_id=a["id"]).count() == 1
    assert b"Nothing to do" in o.get("/ops/outside").content


def test_callbacks_need_their_secret_address(client: Api, shop: dict) -> None:  # noqa: F811
    p = new_payment(client, shop)
    a = pay_with(client, p["id"], "telebirr").json()["attempt"]
    forged = client.c.post(f"/pay/callback/{a['id']}/{'0' * 40}", {"trade_status": "Completed"}, format="json")
    assert forged.status_code == 404
    real = f"/pay/callback/{a['id']}/{services.callback_token(PaymentAttempt.objects.get().id)}"
    assert client.c.post(real, {"trade_status": "Completed"}, format="json").status_code == 200
    assert Payment.objects.get(id=p["id"]).status == "PENDING"  # a callback is a reason to ask, not an answer


def test_test_mode_never_touches_the_ledger(client: Api, bob: TestUser, shop: dict) -> None:  # noqa: F811
    keys = client.post("/v1/merchants/me/keys", {"livemode": False}, headers=bob.h).json()
    h = {"Authorization": f"Bearer {keys['secret']['key']}"}
    p = client.post("/v1/checkout/initialize", {"amount": 9_000, "currency": "ETB", "tx_ref": "tt"}, headers=h).json()
    services.choose_sandbox_outcome(pay_with(client, p["id"], "card").json()["attempt"]["id"], "pay")
    v = client.get("/v1/checkout/verify/tt", headers=h).json()
    assert v["status"] == "succeeded" and v["payer"] == "Test card ending 0008" and v["entry_id"] is None
    assert balance(client, bob, "ETB", "MERCHANT_BALANCE") == 0


# --- the real connectors, against servers that behave like the providers' ----------------------------------------
@pytest.fixture
def live(monkeypatch: Any) -> Any:
    monkeypatch.setitem(settings.BILYON, "METHODS", {"telebirr": "live", "mpesa": "live", "card": "live"})
    yield
    for m in ("telebirr", "mpesa", "card"):
        services.use_connector(m, None)


KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption()).decode()


class FakeTelebirr:
    def __init__(self) -> None:
        self.orders: dict[str, dict] = {}
        self.tokens = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        assert req.headers["X-APP-Key"] == "fabric"
        if req.url.path.endswith("/token"):
            self.tokens += 1
            assert body == {"appSecret": "s3cret"}
            return httpx.Response(200, json={"token": "Bearer abc", "expirationDate": "20270101000000"})
        assert req.headers["Authorization"] == "Bearer abc"
        # telebirr's own check: every field signed, sorted, RSA-PSS with a 32-byte salt
        KEY.public_key().verify(base64.b64decode(body["sign"]), Telebirr.signing_text(body).encode(),
                                padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256())
        biz = body["biz_content"]
        assert biz["appid"] == "app1" and biz["merch_code"] == "200200"
        if body["method"] == "payment.preorder":
            assert biz["merch_order_id"].isalnum() and biz["total_amount"] == "500.00"
            self.orders[biz["merch_order_id"]] = {"order_status": "WAIT_PAY"}
            return httpx.Response(200, json={"code": "0", "result": "SUCCESS", "biz_content": {"prepay_id": "pre1"}})
        if body["method"] == "payment.queryorder":
            return httpx.Response(200, json={"code": "0", "biz_content": self.orders[biz["merch_order_id"]]})
        return httpx.Response(200, json={"code": "0", "biz_content": {"refund_status": "REFUND_SUCCESS",
                                                                      "refund_order_id": "rf1"}})


def test_telebirr_connector(client: Api, bob: TestUser, shop: dict, live: None) -> None:  # noqa: F811
    fake = FakeTelebirr()
    services.use_connector("telebirr", Telebirr({
        "API_URL": "https://t.example/apiaccess/payment/gateway", "WEB_URL": "https://t.example/payment/web/paygate",
        "FABRIC_APP_ID": "fabric", "APP_SECRET": "s3cret", "APP_ID": "app1", "MERCHANT_CODE": "200200",
        "PRIVATE_KEY": PEM}, httpx.MockTransport(fake)))
    p = new_payment(client, shop, tx_ref="tb")
    a = pay_with(client, p["id"], "telebirr").json()["attempt"]
    url = urlsplit(a["action"]["url"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "t.example" and q["prepay_id"] == "pre1" and q["trade_type"] == "Checkout"
    KEY.public_key().verify(base64.b64decode(q["sign"]), Telebirr.signing_text(
        {k: q[k] for k in ("appid", "merch_code", "nonce_str", "prepay_id", "timestamp")}).encode(),
        padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256())
    order = next(iter(fake.orders))
    assert public(client, p["id"])["status"] == "pending"
    fake.orders[order] = {"order_status": "PAY_SUCCESS", "total_amount": "5.00", "trans_currency": "ETB", "trans_id": "X1"}
    assert public(client, p["id"])["status"] == "pending"  # 5 birr isn't 500 birr
    assert PaymentAttempt.objects.get(id=a["id"]).status == "RETURNED"
    b = pay_with(client, p["id"], "telebirr").json()["attempt"]
    fake.orders[list(fake.orders)[-1]] = {"order_status": "PAY_SUCCESS", "total_amount": "500.00",
                                          "trans_currency": "ETB", "trans_id": "X2"}
    assert client.c.get(f"/pay/return/{b['id']}").url == f"/checkout/{p['id']}"
    v = client.get("/v1/checkout/verify/tb", headers=sk(shop)).json()
    assert v["status"] == "succeeded" and fake.tokens == 1  # one token served every call
    # we gave up on an order after a day, and then telebirr calls: it was paid after all
    late = new_payment(client, shop, tx_ref="late")
    c = pay_with(client, late["id"], "telebirr").json()["attempt"]
    PaymentAttempt.objects.filter(id=c["id"]).update(created_at=timezone.now() - timedelta(hours=25))
    public(client, late["id"])
    assert PaymentAttempt.objects.get(id=c["id"]).status == "FAILED"
    fake.orders[list(fake.orders)[-1]] = {"order_status": "PAY_SUCCESS", "total_amount": "500.00",
                                          "trans_currency": "ETB", "trans_id": "X3"}
    assert client.c.post(f"/pay/callback/{c['id']}/{services.callback_token(PaymentAttempt.objects.get(id=c['id']).id)}",
                         {}, content_type="application/json").status_code == 200
    assert client.get("/v1/checkout/verify/late", headers=sk(shop)).json()["status"] == "succeeded"


def test_mpesa_connector_trusts_only_its_own_callback(client: Api, shop: dict, live: None) -> None:  # noqa: F811
    seen: list[dict] = []

    def fake(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/token/generate":
            assert req.headers["Authorization"] == "Basic " + base64.b64encode(b"ck:cs").decode()
            return httpx.Response(200, json={"access_token": "tok", "expires_in": "3599"})
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"ResponseCode": "0", "CheckoutRequestID": "ws_CO_1",
                                         "MerchantRequestID": seen[-1]["MerchantRequestID"]})

    services.use_connector("mpesa", Mpesa({"API_URL": "https://m.example", "CONSUMER_KEY": "ck", "CONSUMER_SECRET": "cs",
                                           "SHORT_CODE": "6564", "PASS_KEY": "pk"}, httpx.MockTransport(fake)))
    p = new_payment(client, shop, tx_ref="mp")
    pay_with(client, p["id"], "mpesa", PHONE)
    sent = seen[0]
    assert sent["Amount"] == 500 and sent["PhoneNumber"] == "251711223344"
    assert base64.b64decode(sent["Password"]).decode() == f"6564pk{sent['Timestamp']}"
    path = urlsplit(sent["CallBackURL"]).path

    def cb(**over: Any) -> dict:
        return {"Envelope": {"Body": {"stkCallback": {
            "MerchantRequestID": sent["MerchantRequestID"], "CheckoutRequestID": "ws_CO_1", "ResultCode": 0,
            "CallbackMetadata": {"Item": [{"Name": "Amount", "Value": 500}, {"Name": "MpesaReceiptNumber", "Value": "QX9"}]},
            **over}}}}

    client.c.post(path, cb(CheckoutRequestID="ws_CO_2"), format="json")  # somebody else's request
    assert client.get("/v1/checkout/verify/mp", headers=sk(shop)).json()["status"] == "pending"
    client.c.post(path, cb(), format="json")
    client.c.post(path, cb(), format="json")  # they call twice
    v = client.get("/v1/checkout/verify/mp", headers=sk(shop)).json()
    assert v["status"] == "succeeded" and v["payer"] == "0711...44"
    # the refund leaves over the payout connection, once, and finishes when the bank side confirms
    client.post("/v1/refunds", {"tx_ref": "mp", "amount": 40_000}, headers=sk(shop, **{"Idempotency-Key": "mp-refund-1"}))
    assert Payment.objects.get(tx_ref="mp").refunds.get().status == "PENDING"
    services.send_refund(Payment.objects.get(tx_ref="mp").refunds.get().id)
    assert Payment.objects.get(tx_ref="mp").refunds.get().status == "SUCCEEDED"
    assert reconcile.run()["ok"]


def test_card_connector(client: Api, shop: dict, live: None) -> None:  # noqa: F811
    orders: dict[str, dict] = {}
    refunds: dict[str, dict] = {}

    def fake(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == "Basic " + base64.b64encode(b"merchant.BILYON:pw").decode()
        path = req.url.path.removeprefix("/api/rest/version/100/merchant/BILYON")
        if path == "/session":
            b = json.loads(req.content)
            assert b["apiOperation"] == "INITIATE_CHECKOUT" and b["order"]["amount"] == "500.00"
            orders[b["order"]["id"]] = {}
            return httpx.Response(201, json={"result": "SUCCESS", "session": {"id": "SESSION1"}, "successIndicator": "z"})
        if "/transaction/" in path:
            if req.method == "PUT":
                refunds[path] = {"result": "SUCCESS"}
            return httpx.Response(200 if path in refunds else 400, json=refunds.get(path, {"result": "ERROR"}))
        o = orders.get(path.split("/")[-1])
        return httpx.Response(200 if o else 400, json=o or {"result": "ERROR"})

    services.use_connector("card", Cards({"GATEWAY_URL": "https://bank.example", "MERCHANT_ID": "BILYON", "PASSWORD": "pw"},
                                         httpx.MockTransport(fake)))
    p = new_payment(client, shop, tx_ref="cd")
    a = pay_with(client, p["id"], "card").json()["attempt"]
    page = client.c.get(urlsplit(a["action"]["url"]).path)
    assert b"SESSION1" in page.content and "script-src https://bank.example" in page["Content-Security-Policy"]
    assert public(client, p["id"])["status"] == "pending"
    orders[next(iter(orders))] = {
        "status": "CAPTURED", "totalCapturedAmount": 500.0, "currency": "ETB", "id": "o1",
        "sourceOfFunds": {"provided": {"card": {"brand": "VISA", "number": "450875xxxxxx1019"}}}}
    assert public(client, p["id"])["status"] == "succeeded"
    assert client.get("/v1/checkout/verify/cd", headers=sk(shop)).json()["payer"] == "Visa ending 1019"
    client.post("/v1/refunds", {"tx_ref": "cd", "amount": 40_000}, headers=sk(shop, **{"Idempotency-Key": "cd-refund-1"}))
    assert len(refunds) == 1 and Payment.objects.get(tx_ref="cd").refunds.get().status == "SUCCEEDED"
