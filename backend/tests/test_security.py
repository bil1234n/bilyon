"""The defences themselves: key separation, PIN storage, encryption at rest, two-step codes, QR sign-in, page policy,
outgoing-request safety, limits and production guard rails."""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.hashers import make_password
from django.test import Client, RequestFactory

from apps.accounts import phone as phone_svc
from apps.accounts import pins, security, totp
from apps.accounts.models import OtpChallenge, TrustedDevice, User
from apps.compliance import services as compliance
from apps.compliance.models import KycSubmission, RiskCase
from apps.core import nethttp
from apps.core.crypto import keys, tokens, vault
from apps.core.errors import BilyonError, Unauthorized
from apps.merchants.models import Merchant, WebhookEndpoint
from tests.conftest import Api, TestUser, balance, confirmed, fund
from tests.softphone import SoftPhone


@pytest.fixture(autouse=True)
def sms() -> Any:
    out: list[tuple[str, str]] = []
    phone_svc.set_sms_sender(lambda to, msg: out.append((to, msg)))
    yield out
    phone_svc.set_sms_sender(None)


# --- keys, PINs, encryption at rest --------------------------------------------------------------------------------
def test_each_token_type_has_its_own_key_and_secrets_can_rotate(settings: Any) -> None:
    session = tokens.issue_session("u", "s")
    assert tokens.decode(session, typ="session")["sub"] == "u"
    with pytest.raises(Unauthorized):
        tokens.decode(session, typ="step_up")
    assert len({keys.subkey(x) for x in ("token/session", "token/step_up", "otp", "pin-pepper")}) == 4
    old = settings.BILYON["SESSION_SECRET"]
    settings.BILYON = {**settings.BILYON, "SESSION_SECRET": "n" * 48, "SESSION_SECRET_PREVIOUS": [old]}
    assert tokens.decode(session, typ="session")["sub"] == "u"  # signed with the retired secret: still fine
    settings.BILYON = {**settings.BILYON, "SESSION_SECRET_PREVIOUS": []}
    with pytest.raises(Unauthorized):
        tokens.decode(session, typ="session")


def test_pin_hashes_are_peppered_argon2id_and_old_ones_upgrade(settings: Any) -> None:
    uid = uuid.uuid4()
    settings.BILYON = {**settings.BILYON, "PIN_HASHER": "argon2pin"}
    h = pins.hash_pin(uid, "482915")
    assert re.match(r"v2\$1\$argon2pin\$argon2id\$v=19\$m=32768,t=3,p=1\$", h) and len(h) <= 200
    assert pins.verify_pin(uid, "482915", h) == (True, False)
    assert pins.verify_pin(uid, "482916", h)[0] is False
    assert pins.verify_pin(uuid.uuid4(), "482915", h)[0] is False  # bound to the person: hashes can't be swapped
    with_other_pepper = {**settings.BILYON, "PIN_PEPPER": "x" * 48}
    good, settings.BILYON = settings.BILYON, with_other_pepper
    assert pins.verify_pin(uid, "482915", h)[0] is False  # a stolen database is useless without the pepper
    settings.BILYON = {**with_other_pepper, "PIN_PEPPER_ID": "2", "PIN_PEPPER_PREVIOUS": {"1": good["PIN_PEPPER"]}}
    assert pins.verify_pin(uid, "482915", h) == (True, True)  # rotated: right, and due for a new hash
    # A PIN stored by the previous version signs in once and is re-hashed.
    p = SoftPhone("0911300001")
    p.signup("oldhash")
    User.objects.filter(handle="oldhash").update(pin_hash=make_password("482915"))
    p.login()
    assert User.objects.get(handle="oldhash").pin_hash.startswith("v2$")


def test_sealed_values_cannot_be_read_changed_or_moved() -> None:
    blob = vault.seal(b"FIN 123412341234", "kyc:1")
    assert b"1234" not in blob and vault.open_(blob, "kyc:1") == b"FIN 123412341234"
    with pytest.raises(vault.SealError):
        vault.open_(blob, "kyc:2")
    with pytest.raises(vault.SealError):
        vault.open_(blob[:-1] + bytes([blob[-1] ^ 1]), "kyc:1")


def test_id_documents_and_webhook_secrets_are_encrypted_in_the_database(client: Api, alice: TestUser, bob: TestUser
                                                                        ) -> None:
    body = {"level": 1, "full_name": "Alice Wanjiru", "date_of_birth": "1992-03-04", "id_type": "fayda",
            "id_number": "1234 1234 1234"}
    assert client.post("/v1/me/kyc", body, headers=alice.h).status_code in (200, 201)
    row = KycSubmission.objects.get(user_id=alice.id)
    assert row.id_number.startswith("s1.") and row.id_number_plain == "123412341234"
    # The same document on a second account raises a case without anyone decrypting anything.
    client.post("/v1/me/kyc", {**body, "full_name": "Bob"}, headers=bob.h)
    assert RiskCase.objects.get(rule="shared_id").user_id == uuid.UUID(bob.id)
    # After approval the public name is the checked one.
    staff = User.objects.create_user("officer1", "Officer", is_staff=True)
    compliance.review_kyc(staff, row.id, True)
    assert client.get("/v1/me", headers=alice.h).json()["user"]["display_name"] == "Alice Wanjiru"

    client.post("/v1/merchants", {"name": "Kaldi", "category": "food"}, headers=bob.h)
    r = client.post("/v1/merchants/me/webhooks", {"url": "https://shop.example/hook"}, headers=bob.h)
    ep = WebhookEndpoint.objects.get()
    assert r.json()["secret"].startswith("whsec_") and ep.secret.startswith("s1.")
    assert ep.signing_secret == r.json()["secret"]


# --- who is calling -------------------------------------------------------------------------------------------------
def test_caller_address_only_trusts_our_own_proxies(settings: Any) -> None:
    req = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 41.90.1.2", REMOTE_ADDR="10.0.0.5")
    settings.BILYON = {**settings.BILYON, "TRUSTED_PROXY_COUNT": 0}
    assert security.client_ip(req) == "10.0.0.5"
    settings.BILYON = {**settings.BILYON, "TRUSTED_PROXY_COUNT": 1}
    assert security.client_ip(req) == "41.90.1.2"  # added by our load balancer; 6.6.6.6 is what the caller typed
    bad = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="<script>", REMOTE_ADDR="10.0.0.5")
    assert security.client_ip(bad) is None


# --- web sign-in ----------------------------------------------------------------------------------------------------
def test_authenticator_codes_match_the_rfc_and_work_once() -> None:
    rfc = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # RFC 6238 test secret "12345678901234567890"
    assert [totp.code_at(rfc, t // 30) for t in (59, 1111111109, 2000000000)] == ["287082", "081804", "279037"]
    u = User.objects.create_user("sami", "Sami")
    secret = totp.new_secret()
    with pytest.raises(BilyonError):
        totp.enable(u, secret, "000000", None)
    step = int(time.time() // 30)
    backup = totp.enable(u, secret, totp.code_at(secret, step), None)
    assert secret not in User.objects.values_list("totp_secret", flat=True).get()
    with pytest.raises(Unauthorized):
        totp.check(u.id, totp.code_at(secret, step))  # already used to switch it on
    totp.check(u.id, totp.code_at(secret, step + 1))
    totp.check(u.id, backup[0])
    with pytest.raises(Unauthorized):
        totp.check(u.id, backup[0])


def _qr_login(c: Client, path: str = "/dashboard/login") -> tuple[str, int]:
    r = c.get(path)
    return c.session["web_login"]["id"], r.context["number"]


def test_scan_to_sign_in_needs_the_right_number_and_a_confirmation() -> None:
    p = SoftPhone("0911300002")
    p.signup("mahi")
    c = Client(HTTP_USER_AGENT="Mozilla/5.0 (Windows NT 10.0) Chrome/140.0")
    lid, number = _qr_login(c, "/dashboard/login?next=/dashboard/payments")
    assert c.get("/dashboard/login/poll").json() == {"status": "pending"}
    seen = p.get(f"/v1/auth/web-login/{lid}").json()
    assert seen["browser"] == "Chrome on Windows" and number in seen["numbers"] and len(seen["numbers"]) == 3
    body = {"approve": True, "number": number}
    assert p.post(f"/v1/auth/web-login/{lid}", body).json()["error"]["code"] == "STEP_UP_REQUIRED"
    assert p.confirmed("POST", f"/v1/auth/web-login/{lid}", body).json() == {"approved": True}
    assert Client().get("/dashboard/login/poll").json() == {"status": "expired"}  # another browser gets nothing
    assert c.get("/dashboard/login/poll").json() == {"status": "approved", "to": "/dashboard/payments"}
    assert c.get("/dashboard/security").status_code == 200
    # An attacker's QR code sent to a victim: the victim's screen has no matching number, one wrong pick ends it.
    evil = Client()
    lid, number = _qr_login(evil)
    wrong = {"approve": True, "number": number + 1 if number < 99 else 10}
    r = p.confirmed("POST", f"/v1/auth/web-login/{lid}", wrong)
    assert r.json()["error"]["code"] == "WEB_LOGIN_MISMATCH"
    assert evil.get("/dashboard/login/poll").json() == {"status": "denied"}


def test_dashboard_sessions_end_with_the_pin_and_ignore_foreign_redirects() -> None:
    p = SoftPhone("0911300003")
    p.signup("ruth")
    c = Client()

    def sign_in(nxt: str) -> Any:
        OtpChallenge.objects.all().delete()
        r = c.post(f"/dashboard/login?next={nxt}", {"step": "phone", "phone": p.number})
        c.post(f"/dashboard/login?next={nxt}", {"step": "code", "code": r.context["dev_code"]})
        return c.post(f"/dashboard/login?next={nxt}", {"step": "pin", "pin": "482915"})

    for evil in ("https://evil.example/", "//evil.example", "/\\evil.example"):
        assert sign_in(evil)["Location"] == "/dashboard/"
        c.post("/dashboard/logout")
    sign_in("/dashboard/")
    assert c.post("/dashboard/mode/test", {"back": "https://evil.example/"})["Location"] == "/dashboard/"
    assert c.get("/dashboard/security").status_code == 200
    p.post("/v1/me/pin", {"old_pin": "482915", "new_pin": "730264"})
    assert c.get("/dashboard/security")["Location"] == "/dashboard/login"


def test_pages_carry_a_strict_content_policy_and_no_inline_handlers() -> None:
    r = Client().get("/dashboard/login")
    csp = r["Content-Security-Policy"]
    script = next(p for p in csp.split("; ") if p.startswith("script-src"))
    assert "unsafe-inline" not in script and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    assert r["Referrer-Policy"] and r["Permissions-Policy"] and r["X-Content-Type-Options"] == "nosniff"
    root = Path(__file__).resolve().parents[1] / "apps"
    for f in root.rglob("*.html"):
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"\son\w+\s*=\s*[\"']", text), f"inline handler in {f}"
        assert not re.search(r"<script(?![^>]*(src=|nonce=))[^>]*>", text), f"script without a nonce in {f}"


# --- money rules ----------------------------------------------------------------------------------------------------
def test_limits_add_up_across_currencies(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, alice, "ETB", 1_000_000)
    fund(client, alice, "USD", 100_000)

    def pay(amount: int, ccy: str) -> Any:
        return confirmed(client, alice, "/v1/transfers", {"to_handle": "bob", "amount": amount, "currency": ccy})

    assert pay(400_000, "ETB").status_code == 201
    assert pay(3_200, "USD").status_code == 201  # 32 dollars = 4,000 birr
    r = pay(2_400, "USD")  # 3,000 birr more would pass 10,000 for the day
    d = r.json()["error"]["detail"]
    assert r.status_code == 422 and d["limit"] == "daily" and d["currency"] == "USD" and d["remaining"] == 1_600
    assert pay(4_100, "USD").json()["error"]["detail"]["limit"] == "single"  # 41 dollars > 5,000 birr
    assert balance(client, bob, "USD") == 3_200


def test_new_bank_accounts_wait_a_day_and_the_owner_hears_about_it(client: Api, bob: TestUser, settings: Any, sms: list
                                                                   ) -> None:
    from apps.settlements import services as settle

    client.post("/v1/merchants", {"name": "Kaldi", "category": "food"}, headers=bob.h)
    User.objects.filter(id=bob.id).update(phone="+251911300009")
    m = Merchant.objects.get()
    settings.BILYON = {**settings.BILYON, "PAYOUT_NEW_ACCOUNT_HOLD_HOURS": 24}
    settle.add_account(m, m.owner, "cbe", "1000123456789")
    assert "A new payout account was added to Kaldi" in sms[-1][1]
    with pytest.raises(BilyonError) as e:
        settle.create_payout(m, 50_000)
    assert e.value.code == "PAYOUT_ACCOUNT_ON_HOLD"


def test_business_profile_rejects_dangerous_values(client: Api, bob: TestUser) -> None:
    assert client.post("/v1/merchants", {"name": "Ethio Telecom", "category": "other"}, headers=bob.h
                       ).json()["error"]["code"] == "NAME_NOT_ALLOWED"
    client.post("/v1/merchants", {"name": "Kaldi", "category": "food"}, headers=bob.h)
    from apps.merchants.services import update_profile

    m = Merchant.objects.get()
    for bad in ({"website": "javascript:alert(1)"}, {"brand_color": "#\"><im"}, {"support_email": "<b>@x"},
                {"category": "casino"}):
        with pytest.raises(BilyonError):
            update_profile(m, bad)
    update_profile(m, {"website": "https://kaldi.example", "brand_color": "#7A2E62"})
    assert client.get(f"/v1/merchants/lookup/{m.short_code}", headers=bob.h).json()["verified"] is False


# --- outgoing requests ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "192.168.1.1", "100.64.0.1", "0.0.0.0",
                                "::1", "::ffff:127.0.0.1", "::ffff:a9fe:a9fe", "fd00::1", "fe80::1%eth0", "224.0.0.1"])
def test_internal_addresses_are_never_called(ip: str) -> None:
    assert not nethttp.is_public(ip)


def _dns(monkeypatch: Any, *answers: list[str]) -> list[str]:
    """Replace name lookups for outgoing calls only. Each lookup gets the next answer."""
    calls: list[str] = []

    def lookup(host: str, port: int, **_: Any) -> Any:
        calls.append(host)
        return [(2, 1, 6, "", (ip, port)) for ip in answers[min(len(calls), len(answers)) - 1]]

    fake = SimpleNamespace(getaddrinfo=lookup, gaierror=socket.gaierror, SOCK_STREAM=socket.SOCK_STREAM)
    monkeypatch.setattr(nethttp, "socket", fake)
    return calls


def test_webhooks_connect_to_the_address_that_was_checked(monkeypatch: Any) -> None:
    calls = _dns(monkeypatch, ["93.184.216.34"], ["127.0.0.1"])  # rebinding: public when checked, ours a moment later
    sent: dict[str, Any] = {}

    class Stop(Exception):
        pass

    def stream(self: Any, method: str, url: str, **kw: Any) -> Any:
        sent.update(url=url, **kw)
        raise Stop

    monkeypatch.setattr(nethttp.httpx.Client, "stream", stream)
    with pytest.raises(Stop):
        nethttp.fetch("POST", "https://shop.example/hook?x=1", body=b"{}")
    assert sent["url"] == "https://93.184.216.34:443/hook?x=1" and sent["headers"]["Host"] == "shop.example"
    assert sent["extensions"] == {"sni_hostname": "shop.example"} and calls == ["shop.example"]
    _dns(monkeypatch, ["93.184.216.34", "10.0.0.7"])
    with pytest.raises(nethttp.BlockedAddress):
        nethttp.resolve_public("half-internal.example", 443)
    with pytest.raises(nethttp.BlockedAddress):
        nethttp.fetch("GET", "http://shop.example/")


# --- production guard rails -----------------------------------------------------------------------------------------
def _start_production(**env: str) -> str:
    base = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "DATABASE_URL", "PYTHONPATH", "LANG")}
    out = subprocess.run([sys.executable, "-c", "import django; django.setup(); from django.conf import settings as s; "
                          "print('OK', s.BILYON['REQUIRE_HARDWARE_KEYS'], s.BILYON['SANDBOX_OTP'], "
                          "s.BILYON['STAFF_REQUIRE_2FA'], s.DJANGO_ADMIN_ENABLED)"],
                         env={**base, "DJANGO_SETTINGS_MODULE": "config.settings.production", **env},
                         cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=60)
    return (out.stdout + out.stderr).strip().splitlines()[-1]


def test_production_refuses_to_start_unsafely() -> None:
    from apps.core.secrets import _new_signing_key

    good = {"DJANGO_SECRET_KEY": "a" * 50, "BILYON_SESSION_SECRET": "b" * 48, "BILYON_PIN_PEPPER": "c" * 48,
            "BILYON_DATA_KEY": "d" * 48, "BILYON_SERVER_SIGNING_KEY_PEM": _new_signing_key().replace("\n", "\\n"),
            "REDIS_URL": "redis://cache:6379/0", "TRUSTED_PROXY_COUNT": "1", "DJANGO_ALLOWED_HOSTS": "pay.example.et",
            "DATABASE_URL": "postgres://u:p@db.example.et/bilyon",
            "BILYON_SMS_WEBHOOK_URL": "https://sms.example.et/send", "BILYON_PUBLIC_URL": "https://pay.example.et"}
    assert _start_production(**good) == "OK True False True False"
    assert "https://" in _start_production(**{**good, "BILYON_PUBLIC_URL": "http://pay.example.et"})
    assert "TELEBIRR_APP_SECRET" in _start_production(**good, BILYON_TELEBIRR="live")
    assert "BILYON_PAYOUT_API_SECRET" in _start_production(**good, BILYON_PAYOUT_PROVIDER="http")
    for missing in ("BILYON_PIN_PEPPER", "BILYON_DATA_KEY", "REDIS_URL", "TRUSTED_PROXY_COUNT"):
        assert missing in _start_production(**{k: v for k, v in good.items() if k != missing})
    assert "must all be different" in _start_production(**{**good, "BILYON_DATA_KEY": "b" * 48})
    assert "real hosts" in _start_production(**{**good, "DJANGO_ALLOWED_HOSTS": "*"})


def test_software_keys_are_refused_when_hardware_is_required(settings: Any) -> None:
    settings.BILYON = {**settings.BILYON, "REQUIRE_HARDWARE_KEYS": True}
    p = SoftPhone("0911300004")
    fields = {**p.enrol_fields(p.ticket()), "handle": "emulator", "display_name": "Emu Lator", "pin": "482915"}
    r = p.post("/v1/auth/phone/register", {**fields, "key_level": "software"})
    assert r.json()["error"]["code"] == "DEVICE_NOT_SUPPORTED"
    assert p.post("/v1/auth/phone/register", {**fields, "key_level": "strongbox"}).status_code == 201
    assert TrustedDevice.objects.get().key_level == "strongbox"


def test_api_docs_run_only_our_own_scripts(client: Any) -> None:
    page = client.c.get("/api/docs")
    html = page.content.decode()
    assert page.status_code == 200 and "cdn." not in html
    assert not re.search(r"<script(?![^>]*src=)[^>]*>\s*\S", html)  # no inline script: the page policy would refuse it
    assert client.c.get("/api/schema").status_code == 200
