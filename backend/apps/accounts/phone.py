"""Phone number + PIN sign-in: type your number, confirm it once per phone with an SMS code, and from then on sign in
with a 6-digit PIN or your fingerprint / face.

Security model
* **Something you have + something you know.** A PIN only works from a *trusted phone*: one that proved control of
  the number by SMS and showed a P-256 key generated inside its security chip. Every request in the session is
  signed by that key (see deviceproof.py), so a leaked PIN, a stolen token or a copied backup is useless.
* **Codes.** 6-digit SMS codes, single-use, 5 minutes, 5 guesses, resend cooldown, caps per number, per network and
  per number *and* network. Only an HMAC of the code is stored. Asking for a code never reveals whether a number
  has an account. SMS only goes to allowed country prefixes (SMS-pumping fraud).
* **Lockout.** 5 wrong PINs lock PIN use for 15 min, doubling on each further lockout (capped at 24 h). Only a
  trusted phone can try a PIN at all, so strangers can't lock you out.
* **PIN storage.** Keyed with a pepper that isn't in the database, then Argon2id (pins.py).
* **Fingerprint / face.** A second hardware key that the phone releases only after a match. The PIN is still asked
  for every BIO_PIN_MAX_AGE_DAYS and after a reset.
* **SIM swap.** A PIN reset by SMS signs everyone out, turns biometrics off, tells your other phones and starts a
  24-hour window with small limits and no new offline money, cash-out or bank payout. Any of your other trusted
  phones can freeze the account with one tap, without signing in.
"""
from __future__ import annotations

import logging
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

import httpx
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts import deviceproof, pins, security, sessions
from apps.accounts.models import OtpChallenge, TrustedDevice, User
from apps.accounts.services import check_public_name, normalize_handle
from apps.core import throttle
from apps.core.crypto import keys, tokens
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound, StepUpRequired, Unauthorized

log = logging.getLogger("bilyon.auth")
TICKET_TTL = 600
_WEAK = {"123123", "121212", "112233", "159753", "147258", "102030", "123321", "696969", "520520", "111222",
         "000111", "101010"}


# --- phone numbers ---------------------------------------------------------------------------------------------
def normalize_phone(raw: str) -> str:
    """To E.164. National formats use BILYON_DEFAULT_COUNTRY_CODE (Ethiopia: 0911 23 45 67 -> +251911234567)."""
    s = re.sub(r"[\s\-().]", "", raw or "")
    cc = settings.BILYON["DEFAULT_COUNTRY_CODE"]
    if s.startswith("00"):
        s = "+" + s[2:]
    if not s.startswith("+"):
        s = s[1:] if s.startswith("0") else s
        s = f"+{cc}{s}"
    if not re.fullmatch(r"\+[1-9]\d{7,14}", s):
        raise BilyonError("Enter a valid phone number", code="INVALID_PHONE")
    if s.startswith("+251") and not re.fullmatch(r"\+251[79]\d{8}", s):
        raise BilyonError("Ethiopian mobile numbers start with 9 or 7 and have 9 digits", code="INVALID_PHONE")
    return s


def mask_phone(phone: str) -> str:
    return f"{phone[:4]} •••• {phone[-4:]}" if len(phone) > 8 else phone


# --- PIN policy -------------------------------------------------------------------------------------------------
def validate_new_pin(pin: str, phone: str | None = None) -> None:
    if not re.fullmatch(r"\d{6}", pin or ""):
        raise BilyonError("PIN must be exactly 6 digits", code="PIN_FORMAT")
    digits = [int(c) for c in pin]
    steps = {b - a for a, b in zip(digits, digits[1:], strict=False)}
    if len(set(pin)) == 1 or steps in ({1}, {-1}) or pin in _WEAK or (phone and phone.endswith(pin)):
        raise BilyonError("This PIN is too easy to guess. Avoid repeats, sequences and your phone number.",
                          code="PIN_TOO_WEAK")


def set_pin(user: User, pin: str) -> None:
    validate_new_pin(pin, user.phone)
    user.pin_hash = pins.hash_pin(user.id, pin)
    user.pin_failed_attempts = 0
    user.pin_locked_until = None


def check_pin(user_id: uuid.UUID, pin: str, request: Any = None) -> User:
    """Verify a PIN with lockout. The failure counter is committed even though the caller then raises."""
    cfg = settings.BILYON
    with transaction.atomic():
        user = User.objects.select_for_update().get(id=user_id)
        now = timezone.now()
        if not user.pin_hash:
            raise BilyonError("No PIN is set on this account", code="PIN_NOT_SET")
        if user.pin_locked_until and user.pin_locked_until > now:
            raise Forbidden("Too many wrong PINs. Try again later.", code="PIN_LOCKED",
                            detail={"retry_after": int((user.pin_locked_until - now).total_seconds()) + 1})
        ok, stale = (pins.verify_pin(user.id, pin, user.pin_hash) if re.fullmatch(r"\d{6}", pin or "")
                     else (False, False))
        if ok:
            if stale:
                user.pin_hash = pins.hash_pin(user.id, pin)
            if stale or user.pin_failed_attempts or user.pin_locked_until:
                user.pin_failed_attempts, user.pin_locked_until = 0, None
                user.save(update_fields=["pin_hash", "pin_failed_attempts", "pin_locked_until"])
            return user
        user.pin_failed_attempts += 1
        remaining = cfg["PIN_MAX_ATTEMPTS"] - user.pin_failed_attempts
        locked = remaining <= 0
        if locked:
            user.pin_lockouts += 1
            seconds = min(cfg["PIN_LOCK_SECONDS"] * 2 ** (user.pin_lockouts - 1), 24 * 3600)
            user.pin_locked_until = now + timedelta(seconds=seconds)
            user.pin_failed_attempts = 0
        user.save(update_fields=["pin_failed_attempts", "pin_lockouts", "pin_locked_until"])
        security.record(user, "PIN_LOCKED" if locked else "PIN_FAILED", request)
    if locked:
        raise Forbidden("Too many wrong PINs. Try again later.", code="PIN_LOCKED",
                        detail={"retry_after": int((user.pin_locked_until - now).total_seconds())})
    raise Unauthorized("Wrong PIN", code="PIN_INVALID", detail={"attempts_remaining": remaining})


# --- SMS --------------------------------------------------------------------------------------------------------
class SmsSender(Protocol):
    def __call__(self, phone: str, message: str) -> None: ...


def _default_sender(phone: str, message: str) -> None:
    url = settings.BILYON["SMS_WEBHOOK_URL"]
    if not url:  # nobody else reads the log of your own computer; the log of a server is another matter
        log.info("SMS to %s: %s", mask_phone(phone), message if settings.DEBUG else "(no SMS gateway, not sent)")
        return
    httpx.post(url, json={"to": phone, "message": message}, timeout=10,
               headers={"Authorization": f"Bearer {settings.BILYON['SMS_WEBHOOK_TOKEN']}"}).raise_for_status()


_sender: SmsSender = _default_sender


def set_sms_sender(fn: SmsSender | None) -> None:
    global _sender
    _sender = fn or _default_sender


def send_sms(phone: str, message: str) -> bool:
    """Best effort: a down SMS gateway must not undo what the message is about."""
    try:
        _sender(phone, message)
        return True
    except Exception:  # noqa: BLE001
        log.warning("could not send an SMS to %s", mask_phone(phone))
        return False


def notify_sms(user: User, message: str) -> None:
    if user.phone:
        send_sms(user.phone, message)


def new_code() -> str:
    """Six digits nobody can guess. An online test system sends no SMS: there it's the code its owner gives to people."""
    return settings.BILYON["TEST_CODE"] or f"{secrets.randbelow(10**6):06d}"


def code_hint(code: str) -> dict[str, Any]:
    """What the screen that asks for a code may know about it."""
    if settings.BILYON["SANDBOX_OTP"]:
        return {"dev_code": code}
    return {"test_code": True} if settings.BILYON["TEST_CODE"] else {}


def _code_mac(otp_id: uuid.UUID, phone: str, code: str) -> str:
    return keys.mac("otp", f"{otp_id}|{phone}|{code}".encode()).hex()


def _code_ok(otp: OtpChallenge, code: str) -> bool:
    return keys.mac_ok("otp", f"{otp.id}|{otp.phone}|{code}".encode(), bytes.fromhex(otp.code_mac))


def _otp_text(code: str, ttl: int) -> str:
    """The last lines let Android and iPhone fill the code in by themselves, and only for our app and domain."""
    cfg = settings.BILYON
    text = f"{code} is your Bilyon code. It works for {ttl // 60} minutes. Never tell it to anyone, even Bilyon."
    if cfg["SMS_APP_HASH"]:
        text += f"\n{cfg['SMS_APP_HASH']}"
    if cfg["SMS_DOMAIN"]:
        text += f"\n@{cfg['SMS_DOMAIN']} #{code}"
    return text


def start_otp(raw_phone: str, purpose: str = OtpChallenge.Purpose.SIGN_IN, request: Any = None) -> dict[str, Any]:
    """Send a code. The answer is the same whether or not the number has an account, so it can't be used to find out
    who uses Bilyon; what happens next is only told to someone who can read the SMS."""
    cfg = settings.BILYON
    phone = normalize_phone(raw_phone)
    if not phone.startswith(tuple(cfg["SMS_ALLOWED_PREFIXES"])):
        raise BilyonError("Bilyon isn't available for this country yet", code="COUNTRY_NOT_SUPPORTED")
    ip, now = security.client_ip(request) or "local", timezone.now()
    recent = OtpChallenge.objects.filter(phone=phone, created_at__gte=now - timedelta(hours=1))
    last = recent.order_by("-created_at").first()
    if last and (now - last.created_at).total_seconds() < cfg["OTP_RESEND_SECONDS"]:
        wait = cfg["OTP_RESEND_SECONDS"] - int((now - last.created_at).total_seconds())
        raise BilyonError("Please wait before requesting another code", code="OTP_TOO_SOON", status_code=429,
                          detail={"retry_after": wait})
    tired = "Too many codes requested. Try again in an hour."
    # Per network first: someone hammering your number from elsewhere uses up their own allowance, not yours.
    throttle.hit(f"otp:{ip}:{phone}", cfg["OTP_MAX_PER_HOUR"], 3600, tired, "OTP_RATE_LIMITED")
    throttle.hit(f"otp-ip:{ip}", cfg["OTP_MAX_PER_IP_HOUR"], 3600, tired, "OTP_RATE_LIMITED")
    if recent.count() >= cfg["OTP_MAX_PER_HOUR"] * 3:
        raise BilyonError(tired, code="OTP_RATE_LIMITED", status_code=429, detail={"retry_after": 3600})
    code = new_code()
    otp = OtpChallenge(phone=phone, purpose=purpose, expires_at=now + timedelta(seconds=cfg["OTP_TTL_SECONDS"]))
    otp.code_mac = _code_mac(otp.id, phone, code)
    otp.save()
    # A reset for a number without an account looks the same from outside, but no SMS is spent on it.
    if purpose != OtpChallenge.Purpose.RESET_PIN or User.objects.filter(phone=phone, is_active=True).exists():
        if not send_sms(phone, _otp_text(code, cfg["OTP_TTL_SECONDS"])) and purpose != OtpChallenge.Purpose.RESET_PIN:
            otp.delete()  # so they can ask again at once
            raise BilyonError("We couldn't send the SMS. Try again in a minute.", code="SMS_UNAVAILABLE", status_code=503)
        # (a failed reset SMS isn't mentioned: numbers without an account would answer differently)
    return {"otp_id": str(otp.id), "phone": phone, "masked_phone": mask_phone(phone),
            "expires_in": cfg["OTP_TTL_SECONDS"], "resend_after": cfg["OTP_RESEND_SECONDS"], **code_hint(code)}


def verify_otp(otp_id: uuid.UUID, code: str) -> dict[str, Any]:
    """Returns an enrolment ticket: proof that the caller controls the phone, valid for 10 minutes, once."""
    with transaction.atomic():
        otp = OtpChallenge.objects.select_for_update().filter(id=otp_id).first()
        if otp is None or otp.verified_at is not None:
            raise Unauthorized("This code is no longer valid. Request a new one.", code="OTP_INVALID")
        if otp.expires_at <= timezone.now():
            raise Unauthorized("This code has expired. Request a new one.", code="OTP_EXPIRED")
        if otp.attempts >= 5:
            raise Unauthorized("Too many wrong codes. Request a new one.", code="OTP_ATTEMPTS_EXCEEDED")
        otp.attempts += 1
        ok = _code_ok(otp, (code or "").strip())
        if ok:
            otp.verified_at = timezone.now()
        otp.save(update_fields=["attempts", "verified_at"])
    if not ok:
        raise Unauthorized("Wrong code", code="OTP_WRONG", detail={"attempts_remaining": 5 - otp.attempts})
    user = User.objects.filter(phone=otp.phone, is_active=True).first()
    ticket = tokens.issue("enroll", {"otp": str(otp.id), "phone": otp.phone, "pur": otp.purpose}, TICKET_TTL)
    return {"ticket": ticket, "phone": otp.phone, "purpose": otp.purpose, "account_exists": user is not None,
            "user": {"display_name": user.display_name, "handle": user.handle} if user else None}


def peek_ticket(ticket: str, purpose: str) -> dict[str, Any]:
    claims = tokens.decode(ticket, typ="enroll")
    if claims.get("pur") != purpose:
        raise Unauthorized("This verification was for a different action", code="TICKET_INVALID")
    if not OtpChallenge.objects.filter(id=claims["otp"], ticket_used_at__isnull=True).exists():
        raise Unauthorized("This verification was already used", code="TICKET_USED")
    return claims


def consume_ticket(ticket: str, purpose: str) -> str:
    """Single use: the OTP row is marked so a ticket cannot enrol two devices."""
    claims = peek_ticket(ticket, purpose)
    n = OtpChallenge.objects.filter(id=claims["otp"], verified_at__isnull=False, ticket_used_at__isnull=True
                                    ).update(ticket_used_at=timezone.now())
    if n != 1:
        raise Unauthorized("This verification was already used", code="TICKET_USED")
    return str(claims["phone"])


# --- trusted devices --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class DeviceInfo:
    """What a phone says about itself when it enrols. `proof` shows it holds the private half of `key`."""

    device_id: str
    key: str
    proof: str
    name: str = "Phone"
    platform: str = ""
    level: str = TrustedDevice.KeyLevel.SOFTWARE
    signals: dict[str, Any] | None = None


def clean_signals(raw: dict[str, Any] | None) -> dict[str, bool]:
    """What the app noticed about the phone. A hint, never proof: a tampered app can lie, so it only ever takes
    something away (offline money), it never unlocks anything."""
    known = {"rooted", "emulator", "debugger", "hooked", "screen_lock"}
    return {k: bool(v) for k, v in (raw or {}).items() if k in known}


def tampered(dev: TrustedDevice | None) -> bool:
    return dev is not None and bool(dev.signals.get("rooted") or dev.signals.get("hooked"))


def trust_device(user: User, info: DeviceInfo, ticket: str, request: Any) -> TrustedDevice:
    """Bind this install to the account. Trusting the same install again replaces its key. Beyond the limit, the
    least recently used phone is dropped (and signed out)."""
    cfg = settings.BILYON
    if not re.fullmatch(r"[A-Za-z0-9_\-]{8,64}", info.device_id or ""):
        raise BilyonError("device_id must be 8-64 url-safe characters", code="INVALID_DEVICE_ID")
    raw = deviceproof.require_possession(info.key, deviceproof.enroll_text(info.device_id, info.key, ticket),
                                         info.proof)
    if cfg["REQUIRE_HARDWARE_KEYS"] and info.level == TrustedDevice.KeyLevel.SOFTWARE:
        raise BilyonError("This phone can't keep your keys safe, so Bilyon can't run on it",
                          code="DEVICE_NOT_SUPPORTED")
    now = timezone.now()
    for old in TrustedDevice.objects.filter(user=user, device_id=info.device_id, revoked_at__isnull=True):
        untrust(user, old, request, reason="replaced")
    active = list(TrustedDevice.objects.filter(user=user, revoked_at__isnull=True)
                  .order_by("last_used_at", "created_at"))
    for old in active[: max(0, len(active) - cfg["MAX_TRUSTED_DEVICES"] + 1)]:
        untrust(user, old, request, reason="device_limit")
    signals = clean_signals(info.signals)
    dev = TrustedDevice.objects.create(
        user=user, device_id=info.device_id, public_key=raw, key_level=info.level, name=(info.name or "Phone")[:80],
        platform=(info.platform or "")[:16], signals=signals, last_used_at=now, pin_checked_at=now)
    security.record(user, "DEVICE_TRUSTED", request, device=dev.name, key=info.level)
    return dev


def untrust(user: User, dev: TrustedDevice, request: Any, reason: str = "user") -> None:
    TrustedDevice.objects.filter(id=dev.id).update(revoked_at=timezone.now(), bio_public_key=None)
    sessions.revoke(user.id, device=dev)
    security.record(user, "DEVICE_UNTRUSTED", request, device=dev.name, reason=reason)


def device_out(d: TrustedDevice) -> dict[str, Any]:
    return {"id": str(d.id), "name": d.name, "platform": d.platform, "key_level": d.key_level,
            "biometrics": d.bio_public_key is not None, "created_at": d.created_at.isoformat(),
            "last_used_at": d.last_used_at.isoformat() if d.last_used_at else None}


def _session_payload(user: User, token: str, dev: TrustedDevice) -> dict[str, Any]:
    return {"user": {"id": str(user.id), "handle": user.handle, "display_name": user.display_name,
                     "phone": user.phone},
            "session_token": token,
            "device": {"id": str(dev.id), "device_id": dev.device_id, "biometrics": dev.bio_public_key is not None}}


def _find_device(raw_phone: str, device_id: str, request: Any) -> tuple[User, TrustedDevice, deviceproof.Proof]:
    """The trusted phone that signed this (not yet signed-in) request."""
    phone = normalize_phone(raw_phone)
    dev = (TrustedDevice.objects.select_related("user")
           .filter(user__phone=phone, user__is_active=True, device_id=device_id, revoked_at__isnull=True,
                   public_key__isnull=False).first())
    if dev is None:
        raise Unauthorized("Verify this phone with an SMS code first", code="DEVICE_NOT_TRUSTED")
    return dev.user, dev, deviceproof.verify(request, bytes(dev.public_key), None)


# --- flows ------------------------------------------------------------------------------------------------------
def register(ticket: str, handle: str, display_name: str, pin: str, info: DeviceInfo, request: Any) -> dict[str, Any]:
    from apps.ledger import services as ledger
    from apps.links.services import claim_waiting

    handle = normalize_handle(handle)
    display_name = check_public_name(display_name)
    validate_new_pin(pin)
    with transaction.atomic():
        phone = consume_ticket(ticket, OtpChallenge.Purpose.SIGN_IN)
        validate_new_pin(pin, phone)
        if User.objects.filter(phone=phone).exists():
            raise Conflict("This number already has an account. Sign in instead.", code="PHONE_TAKEN")
        if User.objects.filter(handle=handle).exists():
            raise Conflict("That handle is taken", code="HANDLE_TAKEN")
        user = User.objects.create_user(handle, display_name, phone=phone, always_confirm=True)
        set_pin(user, pin)
        user.save()
        ledger.wallet(user.id, settings.BILYON["HOME_CURRENCY"])
        security.record(user, "REGISTERED", request, method="phone")
        claim_waiting(user)  # money people sent to this number before it had a wallet
        dev = trust_device(user, info, ticket, request)
        token = sessions.start(user, request, "pin", dev)
    return _session_payload(user, token, dev)


def enroll_device(ticket: str, pin: str, info: DeviceInfo, request: Any) -> dict[str, Any]:
    """Existing account on a new phone: SMS code (possession of the number) + current PIN (knowledge)."""
    phone = str(peek_ticket(ticket, OtpChallenge.Purpose.SIGN_IN)["phone"])
    user = User.objects.filter(phone=phone, is_active=True).first()
    if user is None:
        raise NotFound("No account for this number. Create one instead.", code="PHONE_NOT_REGISTERED")
    user = check_pin(user.id, pin, request)  # commits its own failure counter; a wrong PIN keeps the ticket
    with transaction.atomic():
        consume_ticket(ticket, OtpChallenge.Purpose.SIGN_IN)
        dev = trust_device(user, info, ticket, request)
        token = sessions.start(user, request, "pin", dev)
        security.record(user, "LOGIN", request, method="pin", device=dev.name)
    notify_sms(user, f"Your Bilyon wallet was just opened on a new phone ({dev.name}). Not you? Open Bilyon on your "
                     "old phone and tap Freeze my account.")
    return _session_payload(user, token, dev)


def pin_login(raw_phone: str, device_id: str, pin: str, request: Any, signals: dict[str, Any] | None = None
              ) -> dict[str, Any]:
    user, dev, _ = _find_device(raw_phone, device_id, request)
    user = check_pin(user.id, pin, request)
    now = timezone.now()
    fresh = {"signals": clean_signals(signals)} if signals else {}  # a phone can be rooted after it joined
    TrustedDevice.objects.filter(id=dev.id).update(last_used_at=now, pin_checked_at=now, **fresh)
    token = sessions.start(user, request, "pin", dev)
    security.record(user, "LOGIN", request, method="pin", device=dev.name)
    return _session_payload(user, token, dev)


def reset_pin(ticket: str, new_pin: str, info: DeviceInfo, request: Any) -> dict[str, Any]:
    with transaction.atomic():
        phone = consume_ticket(ticket, OtpChallenge.Purpose.RESET_PIN)
        user = User.objects.select_for_update().filter(phone=phone, is_active=True).first()
        if user is None:
            raise NotFound("No account for this number", code="PHONE_NOT_REGISTERED")
        set_pin(user, new_pin)
        user.pin_lockouts = 0
        user.pin_reset_at = timezone.now()
        sessions.revoke(user.id, everything=True)
        TrustedDevice.objects.filter(user=user).update(bio_public_key=None, bio_enabled_at=None)
        dev = trust_device(user, info, ticket, request)
        user.pin_reset_device_id = dev.id
        user.save()
        security.record(user, "PIN_RESET", request, device=dev.name)
        token = sessions.start(user, request, "pin", dev)
    notify_sms(user, f"Your Bilyon PIN was changed on {dev.name}. Not you? Open Bilyon on your own phone and tap "
                     "Freeze my account, or call us.")
    return _session_payload(user, token, dev)


def change_pin(user: User, old_pin: str, new_pin: str, request: Any) -> None:
    check_pin(user.id, old_pin, request)
    with transaction.atomic():
        u = User.objects.select_for_update().get(id=user.id)
        if pins.verify_pin(u.id, new_pin, u.pin_hash)[0]:
            raise BilyonError("Choose a PIN you haven't used", code="PIN_REUSED")
        set_pin(u, new_pin)
        u.save(update_fields=["pin_hash", "pin_failed_attempts", "pin_locked_until"])
        # Whoever knew the old PIN is signed out everywhere else.
        sessions.revoke(u.id, all_except=sessions.current_sid(request))
        security.record(u, "PIN_CHANGED", request)


def link_phone(user: User, ticket: str, pin: str, info: DeviceInfo, request: Any) -> dict[str, Any]:
    """A passkey account adds a phone number + PIN (and this phone becomes trusted)."""
    from apps.links.services import claim_waiting

    with transaction.atomic():
        phone = consume_ticket(ticket, OtpChallenge.Purpose.LINK_PHONE)
        u = User.objects.select_for_update().get(id=user.id)
        if u.phone:
            raise Conflict("Your account already has a phone number", code="PHONE_ALREADY_LINKED")
        if User.objects.filter(phone=phone).exists():
            raise Conflict("This number already belongs to an account", code="PHONE_TAKEN")
        u.phone = phone
        set_pin(u, pin)
        u.save()
        security.record(u, "PHONE_LINKED", request, phone=mask_phone(phone))
        claim_waiting(u)
        dev = trust_device(u, info, ticket, request)
    return {"phone": phone, "device": {"id": str(dev.id), "device_id": dev.device_id}}


# --- fingerprint / face -----------------------------------------------------------------------------------------
def _session_device(request: Any) -> TrustedDevice:
    s = sessions.current(request)
    if s is None or s.device is None or s.device_key is None:
        raise Forbidden("Do this from the Bilyon app on your phone", code="PHONE_SESSION_REQUIRED")
    return s.device


def enable_biometrics(user: User, public_key: str, proof: str, request: Any) -> TrustedDevice:
    dev = _session_device(request)
    raw = deviceproof.require_possession(public_key, deviceproof.possession_text("bio", user.id, public_key), proof)
    if raw == bytes(dev.public_key):
        raise BilyonError("The fingerprint key must be a separate key", code="BAD_PUBLIC_KEY")
    TrustedDevice.objects.filter(id=dev.id).update(bio_public_key=raw, bio_enabled_at=timezone.now())
    security.record(user, "BIOMETRICS_ON", request, device=dev.name)
    dev.refresh_from_db()
    return dev


def disable_biometrics(user: User, request: Any) -> TrustedDevice:
    dev = _session_device(request)
    TrustedDevice.objects.filter(id=dev.id).update(bio_public_key=None, bio_enabled_at=None)
    security.record(user, "BIOMETRICS_OFF", request, device=dev.name)
    dev.refresh_from_db()
    return dev


def bio_login(raw_phone: str, device_id: str, signature: str, request: Any) -> dict[str, Any]:
    """Two hardware signatures: the phone key on the request, and the fingerprint/face key on this one attempt."""
    user, dev, proof = _find_device(raw_phone, device_id, request)
    if dev.bio_public_key is None:
        raise Unauthorized("Enter your PIN", code="BIO_NOT_ENABLED")
    text = f"bilyon-bio-login-v1\n{device_id}\n{proof.ts}\n{proof.nonce}".encode()
    if not deviceproof.signature_ok(bytes(dev.bio_public_key), text, _sig(signature)):
        raise Unauthorized("Fingerprint or face was not confirmed", code="BIO_INVALID")
    _bio_allowed(user, dev)
    TrustedDevice.objects.filter(id=dev.id).update(last_used_at=timezone.now())
    token = sessions.start(user, request, "bio", dev)
    security.record(user, "LOGIN", request, method="bio", device=dev.name)
    return _session_payload(user, token, dev)


def _sig(value: str) -> bytes:
    try:
        raw = tokens.b64u_decode(value)
    except Exception:  # noqa: BLE001
        return b""
    return raw if len(raw) == 64 else b""


def _bio_allowed(user: User, dev: TrustedDevice) -> None:
    now = timezone.now()
    if user.pin_locked_until and user.pin_locked_until > now:
        raise Forbidden("Too many wrong PINs. Try again later.", code="PIN_LOCKED",
                        detail={"retry_after": int((user.pin_locked_until - now).total_seconds()) + 1})
    age = timedelta(days=settings.BILYON["BIO_PIN_MAX_AGE_DAYS"])
    if dev.pin_checked_at is None or now - dev.pin_checked_at > age:
        raise Unauthorized("It's been a while. Enter your PIN this time.", code="PIN_NEEDED")


# --- confirming one exact action --------------------------------------------------------------------------------
def _grant(user: User, intent: dict[str, Any], method: str, prior: str | None) -> dict[str, Any]:
    """`prior` is a grant for the same intent by another method: large payments need fingerprint/face, then PIN."""
    ih, amr = tokens.intent_hash(intent), [method]
    if prior:
        claims = tokens.decode(prior, typ="step_up")
        if claims["sub"] != str(user.id) or claims["ih"] != ih:
            raise StepUpRequired("This confirmation was for a different action", code="STEP_UP_MISMATCH")
        amr += claims.get("amr", [])
    return {"step_up_token": tokens.issue_step_up(str(user.id), ih, amr), "intent_hash": ih,
            "expires_in": settings.BILYON["STEP_UP_TTL_SECONDS"], "methods": sorted(set(amr))}


def pin_step_up(user: User, intent: dict[str, Any], pin: str, request: Any, prior: str | None = None
                ) -> dict[str, Any]:
    check_pin(user.id, pin, request)
    s = sessions.current(request)
    if s is not None and s.device_id:
        TrustedDevice.objects.filter(id=s.device_id).update(pin_checked_at=timezone.now())
    security.record(user, "STEP_UP", request, method="pin")
    return _grant(user, intent, "pin", prior)


def bio_step_up(user: User, intent: dict[str, Any], ts: int, signature: str, request: Any,
                prior: str | None = None) -> dict[str, Any]:
    dev = _session_device(request)
    if dev.bio_public_key is None:
        raise Unauthorized("Turn on fingerprint or face first", code="BIO_NOT_ENABLED")
    deviceproof.check_time(ts, settings.BILYON["STEP_UP_TTL_SECONDS"])
    text = f"bilyon-stepup-v1\n{tokens.intent_hash(intent)}\n{ts}".encode()
    if not deviceproof.signature_ok(bytes(dev.bio_public_key), text, _sig(signature)):
        raise Unauthorized("Fingerprint or face was not confirmed", code="BIO_INVALID")
    _bio_allowed(User.objects.get(id=user.id), dev)
    security.record(user, "STEP_UP", request, method="bio")
    return _grant(user, intent, "bio", prior)


# --- "that wasn't me" --------------------------------------------------------------------------------------------
def freeze(user: User, dev: TrustedDevice | None, request: Any) -> None:
    """Stop all money leaving, sign everyone out. Works from a trusted phone even when signed out, because after a
    SIM swap the thief has the number and a new PIN but not this phone."""
    now = timezone.now()
    User.objects.filter(id=user.id, frozen_at__isnull=True).update(
        frozen_at=now, frozen_reason="Frozen by the owner", frozen_by_device_id=dev.id if dev else None)
    sessions.revoke(user.id, everything=True)
    security.record(user, "ACCOUNT_FROZEN", request, device=dev.name if dev else "")
    notify_sms(user, "Your Bilyon account is frozen: no money can leave it. To unfreeze, use the same phone or "
                     "call us.")


def unfreeze(user: User, request: Any) -> None:
    """Only the phone that froze the account can undo it (after a step-up). Holds set by Bilyon need support."""
    dev = _session_device(request)
    if user.frozen_at is None:
        return
    if user.frozen_by_device_id != dev.id:
        raise Forbidden("Only the phone that froze this account can unfreeze it. Contact support.",
                        code="UNFREEZE_NOT_ALLOWED")
    User.objects.filter(id=user.id).update(frozen_at=None, frozen_reason="", frozen_by_device_id=None)
    security.record(user, "ACCOUNT_UNFROZEN", request, device=dev.name)


def device_status(raw_phone: str, device_id: str, request: Any) -> dict[str, Any]:
    """What the PIN screen should warn about before anyone signs in (asked by a trusted phone, signed)."""
    user, dev, _ = _find_device(raw_phone, device_id, request)
    recent = user.pin_reset_at is not None and user.pin_reset_at > timezone.now() - timedelta(days=14)
    elsewhere = recent and user.pin_reset_device_id is not None and user.pin_reset_device_id != dev.id
    others = TrustedDevice.objects.filter(user=user, revoked_at__isnull=True).exclude(id=dev.id)
    new = others.filter(created_at__gt=dev.last_used_at or dev.created_at).order_by("-created_at").first()
    return {"frozen": user.frozen_at is not None, "biometrics": dev.bio_public_key is not None,
            "pin_reset_elsewhere": user.pin_reset_at.isoformat() if elsewhere else None,
            "new_phone": {"name": new.name, "at": new.created_at.isoformat()} if new else None}


def freeze_from_device(raw_phone: str, device_id: str, request: Any) -> None:
    user, dev, _ = _find_device(raw_phone, device_id, request)
    freeze(user, dev, request)
