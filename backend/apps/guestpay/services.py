"""Paying on somebody else's phone: your battery is dead, so you pay at the till on the seller's phone.

What makes that safe enough:
  * Off until the owner turns it on in their own app, with a PIN that only works here and limits they choose.
  * Something you are (face or fingerprint, matched by the national ID service) or something you have (a code sent to
    your number), and then the PIN. Never the wallet PIN.
  * Money can only go to a business we have checked, never to a person: there is no account to run off with it.
  * What is typed is encrypted to us before it leaves the screen (seal.py), on a keypad whose digits move around.
  * The phone learns nothing: an unknown number, a switched-off setting and a wrong PIN all look the same. The real
    reason goes by SMS to the owner of the number, who also hears about every payment and can undo it in one tap.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import timedelta
from functools import lru_cache
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounts import pins, security, sessions
from apps.accounts.models import User
from apps.accounts.phone import code_hint, new_code, normalize_phone, notify_sms, send_sms, validate_new_pin
from apps.core.background import later
from apps.core.crypto import keys
from apps.core.crypto.tokens import b64u
from apps.core.errors import BilyonError, Forbidden, Gone, NotFound
from apps.core.throttle import hit
from apps.guestpay import identity, seal
from apps.guestpay.models import GuestPayment, GuestPaySettings, IdentityCheck
from apps.merchants import services as merchants
from apps.merchants.models import Merchant, Payment

Proof, Status = GuestPayment.Proof, GuestPayment.Status
MAX_TRIES = 3


@lru_cache(maxsize=1)
def _nobody() -> str:
    """A real hash for numbers without one, so checking them takes just as long."""
    return pins.hash_pin(uuid.uuid4(), "000000")


def _birr(amount: int) -> str:
    return f"{amount / 100:,.2f} birr"


# --- the owner's settings (in their own app) ----------------------------------------------------------------------
def settings_out(user: User) -> dict[str, Any]:
    cfg = settings.BILYON
    s = GuestPaySettings.objects.filter(user=user).first()
    p = identity.provider()
    return {
        "enabled": bool(s and s.enabled),
        "locked": bool(s and s.locked_at),
        "per_payment": s.per_payment if s else cfg["GUEST_PAYMENT_DEFAULT_MINOR"],
        "per_day": s.per_day if s else cfg["GUEST_DAY_DEFAULT_MINOR"],
        "face": bool(s and s.identity_subject and p and s.identity_provider == p.name),
        "face_available": p is not None,
        "max_per_payment": cfg["GUEST_PAYMENT_MAX_MINOR"],
        "max_per_day": cfg["GUEST_DAY_MAX_MINOR"],
        "currency": cfg["HOME_CURRENCY"],
    }


def turn_on(user: User, pin: str, per_payment: int, per_day: int, request: Any) -> None:
    cfg = settings.BILYON
    validate_new_pin(pin, user.phone)
    if not user.phone:
        raise BilyonError("Add your phone number first", code="PHONE_REQUIRED")
    if user.pin_hash and pins.verify_pin(user.id, pin, user.pin_hash)[0]:
        raise BilyonError("Choose a different PIN from the one that opens your wallet", code="GUEST_PIN_SAME")
    if (
        not 0 < per_payment <= cfg["GUEST_PAYMENT_MAX_MINOR"]
        or not per_payment <= per_day <= cfg["GUEST_DAY_MAX_MINOR"]
    ):
        raise BilyonError(
            "Choose a lower limit",
            code="GUEST_LIMIT",
            detail={"max_per_payment": cfg["GUEST_PAYMENT_MAX_MINOR"], "max_per_day": cfg["GUEST_DAY_MAX_MINOR"]},
        )
    GuestPaySettings.objects.update_or_create(
        user=user,
        defaults={
            "enabled": True,
            "pin_hash": pins.hash_pin(_pin_scope(user), pin),
            "per_payment": per_payment,
            "per_day": per_day,
            "wrong_pins": 0,
            "locked_at": None,
        },
    )
    security.record(user, "GUEST_PAY_ON", request)


def turn_off(user: User, request: Any = None) -> None:
    if GuestPaySettings.objects.filter(user=user, enabled=True).update(enabled=False):
        security.record(user, "GUEST_PAY_OFF", request)


def _pin_scope(user: User) -> uuid.UUID:
    """Binds the hash to this use: a guest PIN can't be tried against the wallet PIN's hash, or the other way round."""
    return uuid.uuid5(user.id, "guest-pay")


# --- identity checks ----------------------------------------------------------------------------------------------
def _state(check_id: uuid.UUID) -> str:
    return f"{check_id}.{b64u(keys.mac('identity-state', check_id.bytes))[:32]}"


def _subject_hash(provider: str, subject: str) -> str:
    return keys.mac("identity-subject", f"{provider}|{subject}".encode()).hex()


def begin_identity(purpose: str, *, user: User | None = None, guest: GuestPayment | None = None) -> dict[str, Any]:
    p = identity.provider()
    if p is None:
        raise BilyonError("Face checks aren't available yet", code="FACE_NOT_AVAILABLE")
    check_id = uuid.uuid4()
    started = p.start(_state(check_id))
    IdentityCheck.objects.create(
        id=check_id,
        purpose=purpose,
        user=user,
        guest=guest,
        provider=p.name,
        nonce=started.nonce,
        verifier=started.verifier,
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    return {"id": str(check_id), "url": started.url, "simulated": started.url is None}


def finish_identity(check_id: uuid.UUID, code: str) -> bool:
    """The browser came back from the ID service (or the sandbox step was tapped). True when it's the right person."""
    with transaction.atomic():
        c = (
            IdentityCheck.objects.select_for_update(of=("self",))
            .select_related("guest", "user")
            .filter(id=check_id, done_at__isnull=True, expires_at__gt=timezone.now())
            .first()
        )
        if c is None:
            raise Gone("This check ran out. Start again.", code="IDENTITY_EXPIRED")
        c.done_at = timezone.now()
        c.matched = False
        c.save(update_fields=["done_at", "matched"])  # one answer per check, whatever happens next
    p = identity.provider()
    if p is None or p.name != c.provider:
        raise Gone("This check ran out. Start again.", code="IDENTITY_EXPIRED")
    subject = _subject_hash(p.name, p.finish(code, c.nonce, c.verifier))
    if c.purpose == IdentityCheck.Purpose.LINK:
        taken = GuestPaySettings.objects.filter(identity_subject=subject).exclude(user=c.user).exists()
        if taken:
            raise BilyonError("This person's ID is already linked to another wallet", code="IDENTITY_TAKEN")
        GuestPaySettings.objects.filter(user=c.user).update(identity_provider=p.name, identity_subject=subject)
        matched = True
    else:
        g = c.guest
        assert g is not None
        s = GuestPaySettings.objects.filter(user_id=g.user_id).first() if g.user_id else None
        matched = bool(
            s
            and s.identity_provider == p.name
            and s.identity_subject
            and secrets.compare_digest(s.identity_subject, subject)
        )
        if matched:
            GuestPayment.objects.filter(id=g.id, status=Status.STARTED).update(
                proof=Proof.FACE, checked_at=timezone.now()
            )
    IdentityCheck.objects.filter(id=c.id).update(matched=matched)
    return matched


def check_from_state(state: str) -> uuid.UUID:
    raw, _, tag = state.partition(".")
    try:
        check_id = uuid.UUID(raw)
    except ValueError as exc:
        raise NotFound("Unknown check", code="IDENTITY_UNKNOWN") from exc
    if not secrets.compare_digest(_state(check_id).partition(".")[2], tag):
        raise NotFound("Unknown check", code="IDENTITY_UNKNOWN")
    return check_id


# --- at the till ----------------------------------------------------------------------------------------------------
def _why_not(user: User | None, m: Merchant, amount: int) -> str:
    """Empty when this person can pay this amount this way; otherwise a reason only the owner gets to hear."""
    if user is None or not user.is_active:
        return "unknown"
    s = GuestPaySettings.objects.filter(user=user).first()
    if s is None or not s.enabled:
        return "off"
    if s.locked_at:
        return "locked"
    if user.frozen_at or m.owner_id == user.id:
        return "not_allowed"
    if amount > s.per_payment:
        return "over_payment"
    since = timezone.now() - timedelta(hours=24)
    spent = (
        GuestPayment.objects.filter(user=user, status=Status.PAID, created_at__gt=since).aggregate(n=Sum("amount"))["n"]
        or 0
    )
    return "over_day" if spent + amount > s.per_day else ""


def start(
    initiator: User, request: Any, m: Merchant, amount: int, currency: str, raw_phone: str, title: str
) -> dict[str, Any]:
    cfg = settings.BILYON
    s = sessions.current(request)
    if s is None or s.device is None or s.device_key is None:
        raise Forbidden("Do this from the Bilyon app on a phone", code="PHONE_SESSION_REQUIRED")
    if initiator.frozen_at:
        raise Forbidden("Your account is on hold", code="ACCOUNT_FROZEN")
    if m.status != Merchant.Status.ACTIVE or m.verified_at is None:
        raise Forbidden("Only businesses we have checked can take payments this way", code="BUSINESS_NOT_VERIFIED")
    if currency != cfg["HOME_CURRENCY"]:
        raise BilyonError("This way of paying is in birr only", code="GUEST_CURRENCY")
    if not 0 < amount <= cfg["GUEST_PAYMENT_MAX_MINOR"]:
        raise BilyonError(
            "That's too much for paying on another phone",
            code="GUEST_LIMIT",
            detail={"max_per_payment": cfg["GUEST_PAYMENT_MAX_MINOR"]},
        )
    phone = normalize_phone(raw_phone)
    hit(f"guest-dev:{s.device_id}", 40, 3600)
    hit(f"guest-number:{phone}", 6, 3600)
    user = User.objects.filter(phone=phone).first()
    why = _why_not(user, m, amount)
    g = GuestPayment.objects.create(
        initiator=initiator,
        device=s.device,
        merchant=m,
        amount=amount,
        currency=currency,
        title=title[:80],
        phone=phone,
        user=None if why else user,
        refusal=why,
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    if user is not None and why:
        _tell_owner(user, g, why)
    raw, signed = seal.public_key()
    return {**out(g), "seal_key": b64u(raw), "seal_cert": b64u(signed), "checks": checks_offered()}


def checks_offered() -> list[str]:
    """The same for everybody, so it says nothing about the number that was typed."""
    return (["face"] if identity.provider() else []) + ["sms"]


def _tell_owner(user: User, g: GuestPayment, why: str) -> None:
    text = {
        "off": "This is switched off for your wallet. Turn it on under Profile, Pay on another phone.",
        "locked": "This is locked after wrong PINs. Set a new PIN under Profile, Pay on another phone.",
        "over_payment": "It's above the limit you set for one payment.",
        "over_day": "It's above the daily limit you set.",
    }.get(why)
    if text:
        later(
            notify_sms,
            user,
            f"Bilyon: somebody tried to pay {_birr(g.amount)} at {g.merchant.name} with your number "
            f"on another phone. {text}",
        )


def _live(guest_id: uuid.UUID, initiator: User, *, lock: bool = False) -> GuestPayment:
    q = GuestPayment.objects.select_related("merchant", "user", "payment")
    if lock:
        q = q.select_for_update(of=("self",))
    g = q.filter(id=guest_id, initiator=initiator).first()
    if g is None:
        raise NotFound("Payment not found", code="GUEST_NOT_FOUND")
    return g


def _open(g: GuestPayment) -> None:
    if g.status == Status.FAILED or g.expires_at <= timezone.now():
        raise Gone("This payment ran out. Start again.", code="GUEST_EXPIRED")


def send_code(initiator: User, guest_id: uuid.UUID) -> dict[str, Any]:
    with transaction.atomic():
        g = _live(guest_id, initiator, lock=True)
        _open(g)
        if g.codes_sent >= 2:
            raise BilyonError("We've already sent two codes. Start again.", code="GUEST_CODES_USED", status_code=429)
        code = new_code()
        g.codes_sent += 1
        g.code_mac = keys.mac("guest-code", f"{g.id}|{code}".encode()).hex()
        g.save(update_fields=["codes_sent", "code_mac"])
        if g.user_id:
            hit(f"guest-sms:{g.phone}", 6, 3600)
            text = (
                f"{code} lets you pay {_birr(g.amount)} at {g.merchant.name} on their phone. Only type it there "
                "yourself. Not paying anything? Ignore this."
            )
            transaction.on_commit(lambda: later(send_sms, g.phone, text))
    return {"sent": True, "resend": g.codes_sent < 2, **code_hint(code)}


def begin_face(initiator: User, guest_id: uuid.UUID) -> dict[str, Any]:
    g = _live(guest_id, initiator)
    _open(g)
    return begin_identity(IdentityCheck.Purpose.PAY, guest=g)


def confirm(initiator: User, guest_id: uuid.UUID, sealed: str) -> GuestPayment:
    """Check code or face, then the PIN, then pay. A wrong answer says only "couldn't confirm" and counts."""
    failure: BilyonError | None = None
    with transaction.atomic():
        g = _live(guest_id, initiator, lock=True)
        if g.status == Status.PAID:
            return g  # the answer got lost on the way back
        _open(g)
        data = seal.open_(sealed, g.id)
        pin, code = str(data.get("pin", ""))[:12], str(data.get("code", ""))[:12]
        s = GuestPaySettings.objects.select_for_update().filter(user_id=g.user_id).first() if g.user_id else None
        # The same work whether or not the number exists, so the time taken says nothing either.
        pin_ok = pins.verify_pin(_pin_scope(g.user) if g.user else uuid.uuid4(), pin, s.pin_hash if s else _nobody())[0]
        proved = g.checked_at is not None or (
            bool(code and g.code_mac)
            and secrets.compare_digest(keys.mac("guest-code", f"{g.id}|{code}".encode()).hex(), g.code_mac)
        )
        if not (g.user and s and s.enabled and not s.locked_at and pin_ok and proved):
            failure = _wrong(g, s, pin_ok, proved)
        else:
            if g.checked_at is None:
                g.proof, g.checked_at = Proof.SMS, timezone.now()
            _pay(g, s)
    if failure is not None:
        raise failure  # after commit, so the failed try stays counted
    _after_paying(g)
    return g


def _wrong(g: GuestPayment, s: GuestPaySettings | None, pin_ok: bool, proved: bool) -> BilyonError:
    g.tries += 1
    if g.tries >= MAX_TRIES:
        g.status = Status.FAILED
    g.save(update_fields=["tries", "status"])
    if s and not pin_ok and proved:  # somebody who holds the phone or the face, but not the PIN
        s.wrong_pins += 1
        if s.wrong_pins >= MAX_TRIES:
            s.locked_at = timezone.now()
            user, name = g.user, g.merchant.name
            transaction.on_commit(
                lambda: later(
                    notify_sms,
                    user,
                    f"Bilyon: paying on other phones is now locked, after 3 wrong PINs at {name}. Your "
                    "wallet PIN still works. Not you? Open Bilyon and freeze your wallet.",
                )
            )
        s.save(update_fields=["wrong_pins", "locked_at"])
    left = MAX_TRIES - g.tries
    return Forbidden(
        "We couldn't confirm this payment. Check the number, the code and the PIN."
        if left
        else "We couldn't confirm this payment. Pay another way.",
        code="GUEST_NOT_CONFIRMED",
        detail={"tries_left": left},
    )


def _pay(g: GuestPayment, s: GuestPaySettings) -> None:
    assert g.user is not None
    try:
        with transaction.atomic():
            p = merchants.initialize(
                g.merchant,
                amount=g.amount,
                currency=g.currency,
                tx_ref=f"guest-{g.id.hex}",
                title=g.title or "Paid at the till",
                channel=Payment.Channel.GUEST,
                customer_name=g.user.display_name,
            )
            merchants.settle_guest(p, g.user, f"guest:{g.id}")
    except BilyonError as exc:
        # Not enough money, over a limit...: the person's business, not the seller's.
        g.status, g.refusal = Status.FAILED, exc.code.lower()[:20]
        g.save(update_fields=["status", "refusal", "proof", "checked_at"])
        user, message = g.user, exc.message
        transaction.on_commit(
            lambda: later(
                notify_sms,
                user,
                f"Bilyon: your payment of {_birr(g.amount)} at {g.merchant.name} didn't go through. {message}",
            )
        )
        return
    g.payment, g.status = p, Status.PAID
    g.save(update_fields=["payment", "status", "proof", "checked_at"])
    if s.wrong_pins:
        s.wrong_pins = 0
        s.save(update_fields=["wrong_pins"])


def _after_paying(g: GuestPayment) -> None:
    if g.status != Status.PAID or g.user is None or g.payment is None:
        raise Forbidden("The payment didn't go through. We've sent the reason to your phone.", code="GUEST_NOT_PAID")
    security.record(
        g.user, "GUEST_PAY_USED", None, merchant=g.merchant.name, amount=g.amount, payment_id=str(g.payment_id)
    )
    later(
        notify_sms,
        g.user,
        f"Bilyon: you paid {_birr(g.amount)} at {g.merchant.name} on their phone, reference "
        f"{g.payment.ref_id}. Not you? Open Bilyon, Profile, Pay on another phone, and tap That wasn't me.",
    )


def recent(user: User) -> list[dict[str, Any]]:
    rows = (
        GuestPayment.objects.select_related("merchant", "payment")
        .filter(user=user, status=Status.PAID)
        .order_by("-created_at")[:20]
    )
    return [
        {
            "id": str(g.id),
            "payment_id": str(g.payment_id),
            "ref_id": g.payment.ref_id if g.payment else "",
            "merchant": g.merchant.name,
            "amount": g.amount,
            "currency": g.currency,
            "proof": g.proof,
            "paid_at": g.created_at.isoformat(),
        }
        for g in rows
    ]


def not_me(user: User, guest_id: uuid.UUID, request: Any) -> dict[str, Any]:
    """One tap: switch this off, and claim the money back. The amount is held from the shop while we look into it."""
    from apps.disputes import services as disputes

    g = GuestPayment.objects.filter(id=guest_id, user=user, status=Status.PAID).first()
    if g is None:
        raise NotFound("Payment not found", code="GUEST_NOT_FOUND")
    turn_off(user, request)
    d = disputes.open_dispute(user, g.payment_id, "UNAUTHORIZED", "Paid on another phone with my number. It wasn't me.")
    return disputes.out(d)


def out(g: GuestPayment) -> dict[str, Any]:
    return {
        "id": str(g.id),
        "status": g.status.lower(),
        "amount": g.amount,
        "currency": g.currency,
        "title": g.title,
        "merchant": merchants.merchant_public(g.merchant),
        "expires_at": g.expires_at.isoformat(),
        # Only that *a* check was finished. Whose face it was stays between us and the ID service.
        "checked": g.checked_at is not None or IdentityCheck.objects.filter(guest=g, done_at__isnull=False).exists(),
        "payment": merchants.out(g.payment) if g.payment_id and g.payment else None,
    }
