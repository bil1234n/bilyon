"""Paying on the seller's phone: who may, what the seller's phone learns, and what the owner hears about."""

from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.utils import timezone

from apps.accounts import phone as phone_auth
from apps.accounts.models import SecurityEvent
from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u_decode
from apps.disputes.models import Dispute
from apps.guestpay import identity, seal
from apps.guestpay.models import GuestPayment, GuestPaySettings
from apps.ledger import reconcile
from apps.merchants.models import Merchant, Payment
from tests.softphone import SoftPhone

pytestmark = pytest.mark.django_db(transaction=True)
GUEST_PIN = "705316"


@pytest.fixture
def sms():
    sent: list[tuple[str, str]] = []
    phone_auth.set_sms_sender(lambda to, message: sent.append((to, message)))
    yield sent
    phone_auth.set_sms_sender(None)


@pytest.fixture
def shop(sms) -> tuple[SoftPhone, str]:
    p = SoftPhone("0911223344", name="Till phone")
    p.signup("kaleb", name="Kaleb Assefa")
    m = p.post("/v1/merchants", {"name": "Kaldi's Coffee", "category": "food"}).json()["merchant"]
    Merchant.objects.filter(id=m["id"]).update(verified_at=timezone.now())
    return p, m["id"]


@pytest.fixture
def hana(sms) -> SoftPhone:
    p = SoftPhone("0933445566", "device-hana-1", "Hana's phone")
    p.signup("hana", name="Hana Girma")
    p.fund("ETB", 300_000)
    r = p.confirmed("POST", "/v1/me/guest-pay", {"pin": GUEST_PIN, "per_payment": 60_000, "per_day": 100_000})
    assert r.status_code == 200 and r.json()["enabled"], r.text
    return p


def begin(till: SoftPhone, number: str = "0933445566", amount: int = 35_000) -> dict[str, Any]:
    r = till.post("/v1/guest", {"phone": number, "amount": amount, "currency": "ETB", "title": "Lunch"})
    assert r.status_code == 201, r.text
    return r.json()


def confirm(till: SoftPhone, g: dict[str, Any], pin: str = GUEST_PIN, code: str = "") -> Any:
    import uuid

    return till.post(
        f"/v1/guest/{g['id']}/confirm", {"sealed": seal.seal({"pin": pin, "code": code}, uuid.UUID(g["id"]))}
    )


def test_pay_with_a_code_and_the_guest_pin(shop, hana, sms) -> None:
    till, mid = shop
    g = begin(till)
    assert g["checks"] == ["face", "sms"] and g["merchant"]["name"] == "Kaldi's Coffee"
    # The sealing key is signed by the server key every app already holds.
    cert = cose.server_signer().verify(b64u_decode(g["seal_cert"]))
    assert cert["typ"] == seal.TYP and cert["key"] == b64u_decode(g["seal_key"])
    till.post(f"/v1/guest/{g['id']}/code")
    to, text = sms[-1]
    assert to == "+251933445566" and "350.00 birr at Kaldi's Coffee" in text
    r = confirm(till, g, code=re.match(r"\d{6}", text).group())
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "paid" and r.json()["payment"]["status"] == "succeeded"
    assert hana.balance() == 265_000
    p = Payment.objects.get()
    assert p.channel == "GUEST" and str(p.merchant_id) == mid and p.entry.kind == "GUEST_PAYMENT"
    assert "you paid 350.00 birr at Kaldi's Coffee" in sms[-1][1]
    assert SecurityEvent.objects.filter(user_id=hana.user["id"], kind="GUEST_PAY_USED").count() == 1
    assert confirm(till, g).json()["status"] == "paid" and hana.balance() == 265_000  # a retry doesn't pay twice
    reconcile.run()


def test_pay_with_a_face_the_id_service_recognises(shop, hana, sms) -> None:
    till, _ = shop
    link = hana.confirmed("POST", "/v1/me/guest-pay/face").json()
    assert (
        link["simulated"]
        and hana.post(f"/v1/identity/simulated/{link['id']}", {"subject": "face:hana"}).status_code == 200
    )
    assert hana.get("/v1/me/guest-pay").json()["face"] is True

    g = begin(till)
    wrong = till.post(f"/v1/guest/{g['id']}/face").json()
    r = till.post(f"/v1/identity/simulated/{wrong['id']}", {"subject": "face:somebody-else"})
    assert r.json() == {"done": True}  # the till isn't told that it didn't match
    assert confirm(till, g).json()["error"]["code"] == "GUEST_NOT_CONFIRMED"
    right = till.post(f"/v1/guest/{g['id']}/face").json()
    till.post(f"/v1/identity/simulated/{right['id']}", {"subject": "face:hana"})
    assert till.post(f"/v1/identity/simulated/{right['id']}", {"subject": "face:hana"}).status_code == 410  # once
    assert confirm(till, g).json()["status"] == "paid"
    assert GuestPayment.objects.get(id=g["id"]).proof == "face"


def test_the_sellers_phone_learns_nothing(shop, hana, sms) -> None:
    """An unknown number, somebody who never turned this on, and a wrong PIN: same answers, same shape."""
    till, _ = shop
    SoftPhone("0944556677", "device-off-1").signup("off")
    seen = []
    for number in ("0933445566", "0955667788", "0944556677"):
        g = begin(till, number)
        code = till.post(f"/v1/guest/{g['id']}/code").json()
        bad = confirm(till, g, pin="111112", code="000000")
        seen.append((sorted(g), g["checks"], sorted(code), bad.status_code, bad.json()["error"]))
    assert seen[0] == seen[1] == seen[2]
    assert ("+251944556677", True) in [(to, "switched off" in t) for to, t in sms]  # but its owner is told
    assert not [1 for to, _ in sms if to == "+251955667788"]


def test_three_wrong_pins_lock_it_until_the_owner_sets_a_new_one(shop, hana, sms) -> None:
    till, _ = shop
    g = begin(till)
    code = till.post(f"/v1/guest/{g['id']}/code").json()["dev_code"]
    left = [
        confirm(till, g, pin=p, code=code).json()["error"]["detail"]["tries_left"]
        for p in ("111112", "111113", "111114")
    ]
    assert left == [2, 1, 0]
    assert confirm(till, g, code=code).status_code == 410  # even the right PIN is too late now
    assert "locked" in sms[-1][1]
    assert hana.get("/v1/me/guest-pay").json()["locked"] is True
    g2 = begin(till)
    code = till.post(f"/v1/guest/{g2['id']}/code").json()["dev_code"]
    assert confirm(till, g2, code=code).status_code == 403
    assert hana.balance() == 300_000
    assert hana.login()["user"]["handle"] == "hana"  # the wallet PIN was never involved
    r = hana.confirmed("POST", "/v1/me/guest-pay", {"pin": "918273", "per_payment": 60_000, "per_day": 100_000})
    assert r.json()["locked"] is False


def test_limits_and_who_can_be_paid(shop, hana, sms) -> None:
    till, mid = shop
    over = begin(till, amount=70_000)
    assert GuestPayment.objects.get(id=over["id"]).refusal == "over_payment" and "above the limit" in sms[-1][1]
    for _ in range(2):
        g = begin(till, amount=45_000)
        assert confirm(till, g, code=till.post(f"/v1/guest/{g['id']}/code").json()["dev_code"]).status_code == 200
    third = begin(till, amount=45_000)
    assert GuestPayment.objects.get(id=third["id"]).refusal == "over_day"
    Merchant.objects.filter(id=mid).update(verified_at=None)
    r = till.post("/v1/guest", {"phone": "0933445566", "amount": 1_000})
    assert r.json()["error"]["code"] == "BUSINESS_NOT_VERIFIED"


def test_a_friends_phone_can_pay_a_shop_but_nobody_else(shop, hana, sms) -> None:
    _, mid = shop
    friend = SoftPhone("0966778899", "device-friend-1")
    friend.signup("friend")
    code_ = Merchant.objects.get(id=mid).short_code
    g = friend.post("/v1/guest", {"phone": "0933445566", "amount": 20_000, "till": code_}).json()
    otp = friend.post(f"/v1/guest/{g['id']}/code").json()["dev_code"]
    assert confirm(friend, g, code=otp).json()["status"] == "paid"
    assert (
        friend.post("/v1/guest", {"phone": "0933445566", "amount": 20_000}).json()["error"]["code"] == "NOT_A_MERCHANT"
    )
    assert friend.get(f"/v1/guest/{g['id']}").status_code == 200
    stranger = SoftPhone("0977889900", "device-x-1")
    stranger.signup("nosy")
    assert stranger.get(f"/v1/guest/{g['id']}").status_code == 404


def test_not_enough_money_is_told_to_the_owner_not_the_shop(shop, sms) -> None:
    till, _ = shop
    poor = SoftPhone("0988990011", "device-poor-1")
    poor.signup("poor")
    poor.confirmed("POST", "/v1/me/guest-pay", {"pin": GUEST_PIN, "per_payment": 60_000, "per_day": 100_000})
    g = begin(till, "0988990011")
    r = confirm(till, g, code=till.post(f"/v1/guest/{g['id']}/code").json()["dev_code"])
    assert r.json()["error"]["code"] == "GUEST_NOT_PAID" and "money" not in r.json()["error"]["message"].lower()
    assert sms[-1][0] == "+251988990011" and "didn't go through" in sms[-1][1]
    assert Payment.objects.count() == 0


def test_that_wasnt_me(shop, hana, sms) -> None:
    till, _ = shop
    g = begin(till)
    confirm(till, g, code=till.post(f"/v1/guest/{g['id']}/code").json()["dev_code"])
    recent = hana.get("/v1/me/guest-pay").json()["recent"]
    assert [(r["merchant"], r["amount"]) for r in recent] == [("Kaldi's Coffee", 35_000)]
    r = hana.post(f"/v1/me/guest-pay/{recent[0]['id']}/not-me")
    assert r.status_code == 200, r.text
    assert Dispute.objects.get().reason == "UNAUTHORIZED"
    assert GuestPaySettings.objects.get(user_id=hana.user["id"]).enabled is False


def test_turning_it_on_needs_the_owner_and_another_pin(hana, sms) -> None:
    body = {"pin": "482915", "per_payment": 10_000, "per_day": 20_000}
    assert hana.post("/v1/me/guest-pay", body).status_code == 401  # confirm with PIN or fingerprint first
    assert hana.confirmed("POST", "/v1/me/guest-pay", body).json()["error"]["code"] == "GUEST_PIN_SAME"
    assert (
        hana.confirmed("POST", "/v1/me/guest-pay", {**body, "pin": "123456"}).json()["error"]["code"] == "PIN_TOO_WEAK"
    )
    r = hana.confirmed("POST", "/v1/me/guest-pay", {**body, "pin": "918273", "per_payment": 5_000_000})
    assert r.json()["error"]["code"] == "GUEST_LIMIT"


def test_what_is_typed_can_only_be_opened_for_that_payment(shop, hana) -> None:
    till, _ = shop
    a, b = begin(till), begin(till)
    import uuid

    sealed = seal.seal({"pin": GUEST_PIN, "code": ""}, uuid.UUID(a["id"]))
    r = till.post(f"/v1/guest/{b['id']}/confirm", {"sealed": sealed})
    assert r.json()["error"]["code"] == "GUEST_UNREADABLE"


# ---------------------------------------------------------------- Fayda (eSignet)
@pytest.fixture
def fayda(settings, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ours = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = ours.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    settings.BILYON = {
        **settings.BILYON,
        "IDENTITY_PROVIDER": "fayda",
        "FAYDA": {
            "CLIENT_ID": "bilyon",
            "PRIVATE_KEY": pem.decode(),
            "KEY_ID": "k1",
            "ISSUER": "https://esignet.test",
            "AUTHORIZE_URL": "https://esignet.test/authorize",
            "TOKEN_URL": "https://esignet.test/token",
            "JWKS_URL": "https://esignet.test/jwks",
            "REDIRECT_URI": "https://pay.test/identity/return",
            "ACR_VALUES": "mosip:idp:acr:biometrics",
        },
    }
    state: dict[str, Any] = {"nonce": None, "sub": "psut-hana", "acr": "mosip:idp:acr:biometrics", "seen": []}

    def post(url: str, data: dict[str, str], **_: Any) -> httpx.Response:
        claims = jwt.decode(data["client_assertion"], ours.public_key(), algorithms=["RS256"], audience=url)
        state["seen"].append((claims["iss"], data["code"], bool(data["code_verifier"])))
        now = int(time.time())
        token = jwt.encode(
            {
                "iss": "https://esignet.test",
                "aud": "bilyon",
                "sub": state["sub"],
                "nonce": state["nonce"],
                "acr": state["acr"],
                "iat": now,
                "exp": now + 60,
            },
            key,
            algorithm="RS256",
            headers={"kid": "f1"},
        )
        return httpx.Response(200, json={"id_token": token}, request=httpx.Request("POST", url))

    def get(url: str, **_: Any) -> httpx.Response:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        return httpx.Response(200, json={"keys": [{**jwk, "kid": "f1"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(identity.httpx, "post", post)
    monkeypatch.setattr(identity.httpx, "get", get)
    return state


def test_fayda_face_check(client, shop, hana, sms, fayda) -> None:
    till, _ = shop

    def round_trip(start: dict[str, Any]) -> int:
        q = parse_qs(urlparse(start["url"]).query)
        assert q["code_challenge_method"] == ["S256"] and q["acr_values"] == ["mosip:idp:acr:biometrics"]
        fayda["nonce"] = q["nonce"][0]
        return hana.c.get("/identity/return", {"state": q["state"][0], "code": "abc"}).status_code

    assert round_trip(hana.confirmed("POST", "/v1/me/guest-pay/face").json()) == 200
    g = begin(till)
    assert round_trip(till.post(f"/v1/guest/{g['id']}/face").json()) == 200
    assert till.get(f"/v1/guest/{g['id']}").json()["checked"] is True
    assert confirm(till, g).json()["status"] == "paid"
    assert fayda["seen"][-1] == ("bilyon", "abc", True)

    g2 = begin(till, amount=1_000)
    fayda["acr"] = "mosip:idp:acr:generated-code"  # signed in with an SMS code instead of a face
    assert round_trip(till.post(f"/v1/guest/{g2['id']}/face").json()) == 400
    assert confirm(till, g2).status_code == 403
    assert hana.c.get("/identity/return", {"state": "nope", "code": "abc"}).status_code == 400
