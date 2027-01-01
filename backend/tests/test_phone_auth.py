"""Phone + PIN sign-in: hardware-bound phones, lockout, confirmation, SIM-swap protection, revocable sessions."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.accounts import phone as phone_svc
from apps.accounts.models import OtpChallenge, User
from tests.conftest import Api, TestUser, register_user
from tests.softphone import SoftPhone


@pytest.fixture(autouse=True)
def sms() -> Any:
    outbox: list[tuple[str, str]] = []
    phone_svc.set_sms_sender(lambda to, msg: outbox.append((to, msg)))
    yield outbox
    phone_svc.set_sms_sender(None)


def later() -> None:
    """Pretend the last code was sent two minutes ago."""
    OtpChallenge.objects.all().update(created_at=timezone.now() - timedelta(minutes=2))


def test_phone_normalisation_and_weak_pins() -> None:
    assert phone_svc.normalize_phone("0911 23 45 67") == "+251911234567"
    assert phone_svc.normalize_phone("911234567") == "+251911234567"
    assert phone_svc.normalize_phone("+251 711-234-567") == "+251711234567"
    assert phone_svc.normalize_phone("00254712345678") == "+254712345678"
    for bad in ("0811234567", "12345", "+251911"):
        with pytest.raises(Exception):  # noqa: B017
            phone_svc.normalize_phone(bad)
    for weak in ("111111", "123456", "987654", "123123", "12345", "abcdef"):
        with pytest.raises(Exception):  # noqa: B017
            phone_svc.validate_new_pin(weak)
    with pytest.raises(Exception):  # noqa: B017
        phone_svc.validate_new_pin("234567", "+251911234567")  # tail of own phone (also a run)
    with pytest.raises(Exception):  # noqa: B017
        phone_svc.validate_new_pin("345679", "+251911345679")
    phone_svc.validate_new_pin("482915", "+251911234567")


def test_signup_then_pin_login_on_trusted_phone(sms: list) -> None:
    p = SoftPhone("0911234567")
    out = p.signup("abebe")
    assert out["user"]["phone"] == "+251911234567" and "secret" not in out["device"]
    assert "is your Bilyon code" in sms[0][1] and sms[0][0] == "+251911234567"
    me = p.get("/v1/me").json()["user"]
    assert me["has_pin"] and me["always_confirm"]
    p.login()
    assert p.get("/v1/me").status_code == 200

    # Right number, right PIN, right install id, but another phone's key: not even one PIN guess.
    thief = SoftPhone("0911234567")
    r = thief.try_pin("482915")
    assert r.status_code == 401 and r.json()["error"]["code"] == "PROOF_INVALID"
    assert User.objects.get(handle="abebe").pin_failed_attempts == 0
    r = SoftPhone("0911234567", device_id="device-bbbb-2").try_pin("482915")
    assert r.json()["error"]["code"] == "DEVICE_NOT_TRUSTED"


def test_a_stolen_session_token_is_useless_without_the_phone(client: Api) -> None:
    p = SoftPhone("0911000111")
    p.signup("sara")
    bearer = {"Authorization": f"Bearer {p.token}"}
    r = client.get("/v1/me", headers=bearer)
    assert r.status_code == 401 and r.json()["error"]["code"] == "PROOF_REQUIRED"
    other = SoftPhone("0911000111")
    other.token = p.token
    assert other.get("/v1/me").json()["error"]["code"] == "PROOF_INVALID"
    # A captured request can't be sent again, changed, or pointed somewhere else.
    body = b'{"display_name": "Sara T"}'
    proof = p.proof("PATCH", "/v1/me", body)

    def send(data: bytes, signature: str) -> Any:
        return p.c.generic("PATCH", "/v1/me", data, content_type="application/json",
                           headers={**bearer, "Bilyon-Proof": signature})

    assert send(body, proof).status_code == 200
    assert send(body, proof).json()["error"]["code"] == "PROOF_REPLAYED"
    changed = send(b'{"display_name": "Mallory"}', p.proof("PATCH", "/v1/me", body))
    assert changed.json()["error"]["code"] == "PROOF_INVALID"
    # A read signature opens nothing that changes data.
    read = p.get("/v1/me")
    assert read.status_code == 200
    import time

    from apps.accounts import deviceproof

    ts = int(time.time())
    r1 = f"r1;t={ts};s={p.device.sig(deviceproof.read_text(ts, p.token or ''))}"
    assert send(body, r1).json()["error"]["code"] == "PROOF_INVALID"
    # A wrong clock gets the server's time back so the app can correct itself.
    r = send(body, p.proof("PATCH", "/v1/me", body, ts=ts - 3600))
    assert r.json()["error"]["code"] == "PROOF_CLOCK" and abs(r.json()["error"]["detail"]["server_time"] - ts) < 5


def test_enrolment_needs_the_private_key() -> None:
    p = SoftPhone("0911000222")
    fields = p.enrol_fields(p.ticket())
    fields["device_proof"] = SoftPhone().device.sig(b"something else")
    r = p.post("/v1/auth/phone/register", {**fields, "handle": "nokey", "display_name": "No Key", "pin": "482915"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_KEY_PROOF"
    assert not User.objects.filter(handle="nokey").exists()


def test_a_dead_sms_gateway_says_so_and_lets_you_try_again(sms: list) -> None:
    def dead(_phone: str, _text: str) -> None:
        raise OSError("gateway down")

    c = SoftPhone("0911300077")
    phone_svc.set_sms_sender(dead)
    r = c.post("/v1/auth/phone/start", {"phone": "0911300077"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "SMS_UNAVAILABLE"
    phone_svc.set_sms_sender(lambda p, m: sms.append((p, m)))
    assert c.post("/v1/auth/phone/start", {"phone": "0911300077"}).status_code == 200


def test_otp_rules_and_no_account_hints(sms: list) -> None:
    p = SoftPhone("0922000001")
    o = p.post("/v1/auth/phone/start", {"phone": p.number}).json()
    assert "account_exists" not in o and o["masked_phone"].startswith("+251")
    r = p.post("/v1/auth/phone/start", {"phone": p.number})
    assert r.status_code == 429 and r.json()["error"]["code"] == "OTP_TOO_SOON"
    wrong = "000000" if o["dev_code"] != "000000" else "111111"
    r = p.post("/v1/auth/phone/verify", {"otp_id": o["otp_id"], "code": wrong})
    assert r.status_code == 401 and r.json()["error"]["detail"]["attempts_remaining"] == 4
    v = p.post("/v1/auth/phone/verify", {"otp_id": o["otp_id"], "code": o["dev_code"]}).json()
    assert v["account_exists"] is False  # only the person holding the phone learns this
    body = {**p.enrol_fields(v["ticket"]), "handle": "kebede", "display_name": "Kebede", "pin": "582914"}
    assert p.post("/v1/auth/phone/register", body).status_code == 201
    r = p.post("/v1/auth/phone/register", {**body, "handle": "kebede2"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "TICKET_USED"
    weak = SoftPhone("0922000002", device_id="dev-weak-01")
    r = weak.post("/v1/auth/phone/register", {**weak.enrol_fields(weak.ticket()), "handle": "weak",
                                              "display_name": "W", "pin": "123456"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PIN_TOO_WEAK"
    # Resetting the PIN of a number nobody uses looks normal, but costs no SMS.
    sent = len(sms)
    r = p.post("/v1/auth/phone/start", {"phone": "0922999999", "purpose": "reset_pin"})
    assert r.status_code == 200 and len(sms) == sent
    # Premium-rate destinations are refused (SMS pumping).
    r = p.post("/v1/auth/phone/start", {"phone": "+882123456789"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "COUNTRY_NOT_SUPPORTED"


def test_flooding_a_number_from_elsewhere_does_not_lock_its_owner_out() -> None:
    attacker, owner = SoftPhone("0922000009"), SoftPhone("0922000009")
    attacker.c.defaults["REMOTE_ADDR"], owner.c.defaults["REMOTE_ADDR"] = "203.0.113.9", "198.51.100.4"
    codes = []
    for _ in range(6):
        later()
        codes.append(attacker.post("/v1/auth/phone/start", {"phone": attacker.number}).status_code)
    assert codes == [200] * 5 + [429]
    later()
    assert owner.post("/v1/auth/phone/start", {"phone": owner.number}).status_code == 200


def test_new_phone_needs_sms_and_pin_and_lockout_escalates(sms: list) -> None:
    SoftPhone("0933000001").signup("almaz", "736251")
    later()
    p = SoftPhone("0933000001", device_id="second-phone-1", name="iPhone")
    fields = p.enrol_fields(p.ticket())
    r = p.post("/v1/auth/phone/enroll", {**fields, "pin": "000001"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "PIN_INVALID"
    r = p.post("/v1/auth/phone/enroll", {**fields, "pin": "736251"})  # a wrong PIN didn't burn the SMS check
    assert r.status_code == 200, r.text
    assert "opened on a new phone (iPhone)" in sms[-1][1]
    for i in range(5):
        r = p.try_pin("999998")
        assert r.status_code == (401 if i < 4 else 403), r.text
    assert r.json()["error"]["code"] == "PIN_LOCKED" and r.json()["error"]["detail"]["retry_after"] > 800
    assert p.try_pin("736251").json()["error"]["code"] == "PIN_LOCKED"  # even the right PIN waits out the lock
    u = User.objects.get(phone="+251933000001")
    assert u.pin_lockouts == 1
    kinds = list(u.security_events.values_list("kind", flat=True))
    assert "PIN_LOCKED" in kinds and kinds.count("PIN_FAILED") >= 4
    User.objects.filter(id=u.id).update(pin_locked_until=None)
    for _ in range(5):
        p.try_pin("999998")
    u.refresh_from_db()
    assert (u.pin_locked_until - timezone.now()).total_seconds() > 1700  # the second lock lasts twice as long


def test_pin_confirms_one_exact_payment_once(bob: TestUser) -> None:
    p = SoftPhone("0944000001")
    p.signup("tigist", "864213")
    p.fund("ETB", 50_000)
    body = {"to_handle": "bob", "amount": 1_000, "currency": "ETB"}
    r = p.post("/v1/transfers", body, p.idem("pin-transfer-1"))
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED"  # even 10 birr needs the PIN
    d = r.json()["error"]["detail"]
    assert d["methods"] == ["pin"] and d["need"] == "any"
    bad = p.post("/v1/auth/step-up/pin", {"intent": d["intent"], "pin": "111112"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "PIN_INVALID"
    grant = p.pin_grant(d["intent"], "864213")
    ok = p.post("/v1/transfers", body, {**p.idem("pin-transfer-1"), "X-Step-Up-Token": grant})
    assert ok.status_code == 201, ok.text
    retry = p.post("/v1/transfers", body, {**p.idem("pin-transfer-1"), "X-Step-Up-Token": grant})
    assert retry.status_code == 200 and retry.json()["idempotent_replay"]  # same request again is fine
    # The grant doesn't stretch to another amount.
    r = p.post("/v1/transfers", {**body, "amount": 2_000}, {**p.idem("pin-transfer-1"), "X-Step-Up-Token": grant})
    assert r.json()["error"]["code"] == "STEP_UP_MISMATCH"
    # Turning the safeguard off needs the PIN
    assert p.patch("/v1/me", {"always_confirm": False, "pin": "000009"}).status_code == 401
    r = p.patch("/v1/me", {"always_confirm": False, "pin": "864213"})
    assert r.status_code == 200 and r.json()["user"]["always_confirm"] is False


def test_fingerprint_login_and_large_payments_need_both(bob: TestUser) -> None:
    p = SoftPhone("0944000002")
    p.signup("yared", "864213")
    assert p.bio_login().json()["error"]["code"] == "BIO_NOT_ENABLED"
    p.login("864213")
    r = p.enable_bio("864213")
    assert r.status_code == 200 and r.json()["biometrics"]
    assert p._adopt(p.bio_login())["device"]["biometrics"]
    User.objects.filter(handle="yared").update(kyc_level=2)
    p.fund("ETB", 5_000_000)
    small = {"to_handle": "bob", "amount": 60_000, "currency": "ETB"}
    d = p.post("/v1/transfers", small, p.idem("bio-pay-1")).json()["error"]["detail"]
    assert set(d["methods"]) == {"pin", "bio"} and d["need"] == "any"
    r = p.post("/v1/transfers", small, {**p.idem("bio-pay-1"), "X-Step-Up-Token": p.bio_grant(d["intent"])})
    assert r.status_code == 201, r.text
    big = {"to_handle": "bob", "amount": 1_500_000, "currency": "ETB"}
    d = p.post("/v1/transfers", big, p.idem("bio-pay-2")).json()["error"]["detail"]
    assert d["need"] == "all"
    bio = p.bio_grant(d["intent"])
    r = p.post("/v1/transfers", big, {**p.idem("bio-pay-2"), "X-Step-Up-Token": bio})
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED"
    both = p.pin_grant(d["intent"], "864213", prior=bio)
    r = p.post("/v1/transfers", big, {**p.idem("bio-pay-2"), "X-Step-Up-Token": both})
    assert r.status_code == 201, r.text
    # Once a week the PIN itself is needed, whatever the fingerprint says.
    from apps.accounts.models import TrustedDevice

    TrustedDevice.objects.update(pin_checked_at=timezone.now() - timedelta(days=8))
    assert p.bio_login().json()["error"]["code"] == "PIN_NEEDED"


def test_sessions_list_revoke_and_logout_everywhere() -> None:
    p = SoftPhone("0955000001")
    p.signup("dawit", "519372")
    first = p.token
    p.login("519372")
    items = p.get("/v1/me/sessions").json()["items"]
    assert len(items) == 2 and sum(1 for s in items if s["current"]) == 1
    other = next(s for s in items if not s["current"])
    assert p.delete(f"/v1/me/sessions/{other['id']}").status_code == 204
    second, p.token = p.token, first
    r = p.get("/v1/me")
    assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_REVOKED"
    p.token = second
    assert p.post("/v1/auth/logout").json()["revoked"] == 1
    assert p.get("/v1/me").status_code == 401


def test_sim_swap_reset_is_contained(bob: TestUser, sms: list) -> None:
    mine = SoftPhone("0966000001")
    mine.signup("hanna", "604918")
    assert mine.enable_bio("604918").status_code == 200
    mine.fund("ETB", 1_000_000)
    old = mine.token
    later()
    thief = SoftPhone("0966000001", device_id="thief-phone-01", name="Unknown phone")  # has the SIM, not the phone
    thief.reset("730481")
    assert "PIN was changed on Unknown phone" in sms[-1][1]
    mine.token = old
    assert mine.get("/v1/me").status_code == 401  # signed out everywhere
    assert mine.bio_login().json()["error"]["code"] == "BIO_NOT_ENABLED"

    def pay(amount: int, key: str) -> Any:
        return thief.confirmed("POST", "/v1/transfers", {"to_handle": "bob", "amount": amount, "currency": "ETB"},
                               thief.idem(key), pin="730481")

    r = pay(50_000, "cool-big-1")
    assert r.status_code == 422 and r.json()["error"]["code"] == "COOLING_OFF"
    for i in range(9):
        assert pay(10_000, f"cool-small-{i}").status_code == 201
    User.objects.filter(handle="hanna").update(pin_reset_at=timezone.now())
    assert pay(10_000, "cool-small-9").status_code in (201, 403)  # the velocity rule may already have stepped in
    r = pay(10_000, "cool-small-10")
    assert r.status_code in (403, 422), r.text  # 1,000 birr a day in total, however it is sliced
    limits = thief.get("/v1/me/limits?currency=ETB").json()
    assert limits["cooling_off_until"] and limits["single_max"] == 10_000 and limits["daily_limit"] == 100_000
    # No way to turn the balance into cash or offline money during the window.
    r = thief.confirmed("POST", "/v1/links", {"amount": 5_000, "currency": "ETB", "ttl_seconds": 3600, "memo": ""},
                        thief.idem("cool-link-1"), pin="730481")
    assert r.json()["error"]["code"] in ("COOLING_OFF", "RISK_BLOCKED")

    # My own phone, still signed out, shows the warning and can freeze everything with one tap.
    mine.token = None
    known = {"phone": mine.number, "device_id": mine.device_id}
    st = mine.post("/v1/auth/device/status", known).json()
    assert st["pin_reset_elsewhere"] and st["new_phone"]["name"] == "Unknown phone" and st["frozen"] is False
    assert SoftPhone(mine.number).post("/v1/auth/device/freeze", known).status_code == 401  # not from any phone
    assert mine.post("/v1/auth/device/freeze", known).json() == {"frozen": True}
    assert thief.get("/v1/me").status_code == 401
    thief.login("730481")
    assert pay(1_000, "cool-frozen-1").json()["error"]["code"] == "ACCOUNT_FROZEN"
    r = thief.confirmed("POST", "/v1/me/unfreeze", {}, pin="730481")
    assert r.status_code == 403 and r.json()["error"]["code"] == "UNFREEZE_NOT_ALLOWED"


def test_owner_can_freeze_and_unfreeze_from_the_same_phone(bob: TestUser) -> None:
    p = SoftPhone("0966000002")
    p.signup("lidya", "604918")
    p.fund("ETB", 10_000)
    assert p.post("/v1/me/freeze").json() == {"frozen": True}
    p.login("604918")
    body = {"to_handle": "bob", "amount": 1_000, "currency": "ETB"}
    r = p.confirmed("POST", "/v1/transfers", body, p.idem(), pin="604918")
    assert r.json()["error"]["code"] == "ACCOUNT_FROZEN"
    assert p.confirmed("POST", "/v1/me/unfreeze", {}, pin="604918").status_code == 200
    assert p.confirmed("POST", "/v1/transfers", body, p.idem(), pin="604918").status_code == 201


def test_passkey_user_links_phone_and_untrusts_device(client: Api, alice: TestUser) -> None:
    r = client.post("/v1/me/phone/start", {"phone": "0977000001"}, headers=alice.h)
    assert r.status_code == 200
    v = client.post("/v1/auth/phone/verify", {"otp_id": r.json()["otp_id"], "code": r.json()["dev_code"]}).json()
    p = SoftPhone("0977000001", device_id="alice-phone-1")
    r = client.post("/v1/me/phone", {**p.enrol_fields(v["ticket"]), "pin": "391846"}, headers=alice.h)
    assert r.status_code == 200, r.text
    devices = client.get("/v1/me/trusted-devices", headers=alice.h).json()["items"]
    assert len(devices) == 1 and devices[0]["key_level"] == "tee"
    p.login("391846")
    assert not devices[0]["current"] and p.get("/v1/me/trusted-devices").json()["items"][0]["current"]
    assert client.c.delete(f"/v1/me/trusted-devices/{devices[0]['id']}", headers=alice.h).status_code == 204
    assert p.get("/v1/me").status_code == 401
    # Now that she has phone + PIN she may remove her only passkey.
    pk = client.get("/v1/me/passkeys", headers=alice.h).json()["items"][0]["id"]
    assert client.c.delete(f"/v1/me/passkeys/{pk}", headers=alice.h).status_code == 204


def test_change_pin_signs_out_other_phones() -> None:
    p = SoftPhone("0988000001")
    p.signup("selam", "275914")
    later()
    second = SoftPhone("0988000001", device_id="second-phone-9")
    second.enrol("275914")
    assert p.post("/v1/me/pin", {"old_pin": "275914", "new_pin": "275914"}).status_code == 400
    assert p.post("/v1/me/pin", {"old_pin": "275914", "new_pin": "830264"}).status_code == 200
    assert p.get("/v1/me").status_code == 200 and second.get("/v1/me").status_code == 401
    assert second.try_pin("275914").status_code == 401
    second.login("830264")


def test_existing_passkey_flows_still_create_revocable_sessions(client: Api) -> None:
    u = register_user(client, "carol")
    assert client.post("/v1/auth/logout?everywhere=true", headers=u.h).status_code == 200
    assert client.get("/v1/me", headers=u.h).json()["error"]["code"] == "SESSION_REVOKED"


def test_nobody_can_pose_as_a_company(client: Api) -> None:
    p = SoftPhone("0988000002")
    fields = {**p.enrol_fields(p.ticket()), "handle": "helper", "pin": "275914"}
    for name in ("Bilyon Support", "Ethio  Telecom", "Customer\u200b Care", "telebirr"):
        r = p.post("/v1/auth/phone/register", {**fields, "display_name": name})
        assert r.status_code == 400 and r.json()["error"]["code"] in ("NAME_NOT_ALLOWED", "INVALID_NAME"), name
    p._adopt(p.post("/v1/auth/phone/register", {**fields, "display_name": "Telemachus Birra"}))
    User.objects.filter(handle="helper").update(kyc_level=1)
    r = p.patch("/v1/me", {"display_name": "Somebody Else"})
    assert r.json()["error"]["code"] == "NAME_VERIFIED"
