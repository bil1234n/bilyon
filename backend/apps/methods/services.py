"""Money coming in from telebirr, M-PESA or a card: to pay a checkout, or to fill somebody's own wallet.

An attempt is started, the customer finishes it at the provider, and `check` asks the provider how it went. It is called
when the customer comes back, when the provider calls us, while the checkout page is open, and by the sweeper, so a
closed browser or a lost callback never loses a payment. `_record` is the only place an attempt can become paid.

Money that arrives but can't be kept (the customer paid twice, or the amount is wrong) is sent straight back.
"""
from __future__ import annotations

import logging
import secrets
import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.phone import normalize_phone
from apps.core.crypto.keys import mac
from apps.core.errors import BilyonError, Conflict, NotFound
from apps.merchants import services as merchants
from apps.merchants.models import Payment, Refund
from apps.methods import catalog
from apps.methods.connectors.base import Connector, Declined, Found, Unavailable
from apps.methods.connectors.cards import Cards
from apps.methods.connectors.mpesa import Mpesa
from apps.methods.connectors.sandbox import Sandbox
from apps.methods.connectors.telebirr import Telebirr
from apps.methods.models import PaymentAttempt

log = logging.getLogger("bilyon.methods")
Status = PaymentAttempt.Status
MAX_ATTEMPTS = 8
WAITS = (3, 3, 4, 5, 5, 10, 15, 30, 60, 120, 300, 600)  # seconds between checks, then every half hour
GIVE_UP_AFTER = timedelta(hours=24)
_live: dict[str, Connector] = {}


def connector(method: str, which: str) -> Connector:
    if which == "sandbox":
        return Sandbox(method)
    if method not in _live:
        make = {"telebirr": (Telebirr, "TELEBIRR"), "mpesa": (Mpesa, "MPESA"), "card": (Cards, "CARDS")}[method]
        _live[method] = make[0](settings.BILYON[make[1]])
    return _live[method]


def use_connector(method: str, c: Connector | None) -> None:
    """For tests: replace the live connector (None: build it from settings again)."""
    _live.pop(method, None)
    if c is not None:
        _live[method] = c


def callback_token(attempt_id: uuid.UUID) -> str:
    return mac("method-callback", str(attempt_id).encode()).hex()[:40]


def out(a: PaymentAttempt) -> dict[str, Any]:
    return {"id": str(a.id), "method": a.method, "name": catalog.METHODS[a.method].name, "status": a.status.lower(),
            "action": a.action if a.status == Status.WAITING else None, "reason": a.reason or None}


def _wait(a: PaymentAttempt) -> Any:
    return timezone.now() + timedelta(seconds=WAITS[a.checks] if a.checks < len(WAITS) else 1800)


# --- start --------------------------------------------------------------------------------------------------------
def their_number(kind: catalog.Method, phone: str) -> str:
    phone = normalize_phone(phone)
    if kind.prefixes and not (phone.startswith("+251") and phone[4] in kind.prefixes):
        raise BilyonError(f"{kind.name} numbers start with 0{kind.prefixes}", code="WRONG_NETWORK")
    return phone


def start(payment_id: uuid.UUID, method: str, phone: str = "") -> PaymentAttempt:
    kind = catalog.METHODS.get(method)
    if kind is None:
        raise BilyonError("Choose one of the ways to pay shown on the page", code="UNKNOWN_METHOD")
    if kind.needs_phone:
        phone = their_number(kind, phone)
    with transaction.atomic():
        p = Payment.objects.select_for_update(of=("self",)).select_related("merchant").filter(id=payment_id).first()
        if p is None:
            raise NotFound("Payment not found", code="PAYMENT_NOT_FOUND")
        if p.status != Payment.Status.PENDING or p.expires_at <= timezone.now():
            raise Conflict("This payment is no longer open", code="PAYMENT_NOT_PENDING")
        if not catalog.can_use(p, method):
            raise BilyonError(f"This payment can't be made with {kind.name}", code="METHOD_NOT_OFFERED")
        if p.attempts.count() >= MAX_ATTEMPTS:
            raise BilyonError("Too many tries. Ask the shop for a new payment link.", code="TOO_MANY_ATTEMPTS",
                              status_code=429)
        a = PaymentAttempt.objects.create(
            payment=p, method=method, connector=catalog.mode(method) if p.livemode else "sandbox", phone=phone,
            reference=reference(), amount=p.amount, currency=p.currency,
            next_check_at=timezone.now() + timedelta(seconds=WAITS[0]))
    return open_at_provider(a)


def reference() -> str:
    return "BX" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(16))


def open_at_provider(a: PaymentAttempt) -> PaymentAttempt:
    base = settings.BILYON["PUBLIC_URL"]
    try:
        s = connector(a.method, a.connector).start(a, f"{base}/pay/return/{a.id}",
                                                   f"{base}/pay/callback/{a.id}/{callback_token(a.id)}")
    except (Declined, Unavailable) as exc:
        a.status, a.reason, a.finished_at, a.next_check_at = Status.FAILED, exc.message[:160], timezone.now(), None
        a.save()
        raise
    a.action, a.provider_ref, a.state = s.action, s.provider_ref[:80], s.state
    a.save(update_fields=["action", "provider_ref", "state"])
    return a


# --- how did it go? -----------------------------------------------------------------------------------------------
def check(attempt_id: uuid.UUID, *, now: bool = False, reopen: bool = False) -> PaymentAttempt:
    """Ask the provider, at most as often as WAITS allows (`now` when we have a reason to ask at once). `reopen`: the
    provider itself called about an attempt we had given up on, so ask about that one too."""
    a = PaymentAttempt.objects.select_related("payment__merchant").filter(id=attempt_id).first()
    if a is None:
        raise NotFound("Payment not found", code="PAYMENT_NOT_FOUND")
    if a.status != Status.WAITING and not (reopen and a.status == Status.FAILED):
        return a
    if not now and a.next_check_at and a.next_check_at > timezone.now():
        return a
    # claim this check, so ten open tabs don't ask ten times
    if not PaymentAttempt.objects.filter(id=a.id, checks=a.checks).update(checks=a.checks + 1, next_check_at=_wait(a)):
        return a
    try:
        found = connector(a.method, a.connector).look_up(a)
    except BilyonError as exc:
        log.info("%s lookup for %s failed: %s", a.method, a.reference, exc.message)
        return a
    if found.status == "waiting" and a.created_at < timezone.now() - GIVE_UP_AFTER:
        found = Found("failed", reason="Nobody finished this payment.")
    return _record(a.id, found)


def callback(attempt_id: uuid.UUID, token: str, body: dict[str, Any]) -> None:
    """A provider called. Whatever it says, we ask it ourselves; only M-PESA can't be asked."""
    if not secrets.compare_digest(token, callback_token(attempt_id)):
        raise NotFound("Not found", code="NOT_FOUND")
    a = PaymentAttempt.objects.select_related("payment__merchant").filter(id=attempt_id).first()
    if a is None:
        raise NotFound("Not found", code="NOT_FOUND")
    found = connector(a.method, a.connector).read_callback(a, body)
    if found.status == "waiting":
        check(a.id, now=True, reopen=True)
    else:
        _record(a.id, found)


def _record(attempt_id: uuid.UUID, found: Found) -> PaymentAttempt:
    if found.status == "waiting":
        return PaymentAttempt.objects.select_related("payment__merchant").get(id=attempt_id)
    with transaction.atomic():
        pid = PaymentAttempt.objects.filter(id=attempt_id).values_list("payment_id", flat=True).get()
        p = pid and Payment.objects.select_for_update(of=("self",)).select_related("merchant", "merchant__owner").get(id=pid)
        a = PaymentAttempt.objects.select_for_update(of=("self",)).get(id=attempt_id)
        a.payment = p
        late = a.status == Status.FAILED and found.status == "paid"  # we had given up, but it came through after all
        if a.status != Status.WAITING and not late:
            return a
        a.finished_at, a.next_check_at = timezone.now(), None
        if found.status == "failed":
            a.status, a.reason = Status.FAILED, found.reason[:160]
            a.save()
            return a
        a.received, a.reason = found.amount, ""
        a.provider_ref = (found.provider_ref or a.provider_ref)[:80]
        right = found.amount == a.amount and found.currency == a.currency
        if p is None:
            from apps.methods import topups

            topups.arrived(a, found.payer, right)
        elif right and p.status in (Payment.Status.PENDING, Payment.Status.EXPIRED):
            a.status = Status.PAID
            a.save()
            merchants.settle_external(p, method=a.method, payer=found.payer, reference=a.provider_ref)
        else:
            a.status = Status.SURPLUS
            a.reason = "The amount was wrong" if not right else "It was already paid another way"
            a.next_check_at = timezone.now()
            a.save()
            transaction.on_commit(lambda: send_back(a.id))
    return a


# --- money going back ---------------------------------------------------------------------------------------------
def send_back(attempt_id: uuid.UUID) -> None:
    """Return a payment we can't keep. It never entered the ledger, so nothing is booked."""
    a = PaymentAttempt.objects.select_related("payment__merchant").filter(id=attempt_id, status=Status.SURPLUS).first()
    if a is None or not a.received:
        return
    a.checks += 1
    a.next_check_at = _wait(a)
    try:
        r = connector(a.method, a.connector).refund(a, a.received, f"{a.reference}S", a.reason)
    except BilyonError as exc:
        log.warning("couldn't return %s yet: %s", a.reference, exc.message)
        a.save(update_fields=["checks", "next_check_at"])
        return
    if r.status == "done":
        a.status, a.next_check_at = Status.RETURNED, None
    elif r.status == "declined":  # staff have to sort this out by hand: /ops/outside
        a.reason, a.next_check_at = f"{a.reason}. Returning it failed: {r.reason}"[:160], None
    a.save(update_fields=["status", "reason", "checks", "next_check_at"])


def stuck() -> Any:
    """Money we have to give back but couldn't: the provider said no, or two days of trying didn't work."""
    return PaymentAttempt.objects.filter(status=Status.SURPLUS).filter(
        Q(next_check_at=None) | Q(finished_at__lte=timezone.now() - timedelta(days=2)))


def staff_try_again(staff: Any, attempt_id: Any) -> PaymentAttempt:
    from apps.compliance.services import audit, require_staff

    require_staff(staff)
    a = _surplus(attempt_id)
    audit(staff, "outside.try_again", "payment_attempt", a.id, amount=a.received, method=a.method)
    send_back(a.id)
    a.refresh_from_db()
    if a.status != Status.RETURNED:
        raise BilyonError(f"{catalog.METHODS[a.method].name} still didn't take it back. {a.reason}", code="NOT_RETURNED")
    return a


def staff_returned(staff: Any, attempt_id: Any, proof: str) -> PaymentAttempt:
    """Staff gave the money back another way (the provider's own site, a bank transfer) and say how."""
    from apps.compliance.services import audit, require_staff

    require_staff(staff)
    proof = proof.strip()[:80]
    if len(proof) < 6:
        raise BilyonError("Write the number of the transfer that gave the money back", code="PROOF_REQUIRED")
    with transaction.atomic():
        a = _surplus(attempt_id, lock=True)
        a.status, a.next_check_at = Status.RETURNED, None
        a.reason = f"{a.reason.split('. Returning it failed')[0]}. Returned by hand: {proof}"[:160]
        a.save(update_fields=["status", "next_check_at", "reason"])
        audit(staff, "outside.returned_by_hand", "payment_attempt", a.id, amount=a.received, method=a.method, proof=proof)
    return a


def _surplus(attempt_id: Any, lock: bool = False) -> PaymentAttempt:
    rows = PaymentAttempt.objects.select_for_update() if lock else PaymentAttempt.objects.all()
    a = rows.filter(id=attempt_id, status=Status.SURPLUS).first()
    if a is None:
        raise NotFound("That money has already gone back", code="NOT_FOUND")
    return a


def send_refund(refund_id: uuid.UUID) -> None:
    """Pass a refund on to the provider. Asking again with the same reference is safe, and is how we follow it up."""
    r = Refund.objects.select_related("payment").filter(id=refund_id, status=Refund.Status.PENDING).first()
    if r is None:
        return
    a = PaymentAttempt.objects.select_related("payment__merchant").filter(payment=r.payment, status=Status.PAID).first()
    if a is None:  # test payments finished with the simulator
        merchants.finish_refund(r.id, ok=True)
        return
    try:
        done = connector(a.method, a.connector).refund(a, r.amount, "R" + r.id.hex[:23].upper(), r.reason)
    except BilyonError as exc:
        log.warning("refund %s not sent yet: %s", r.id, exc.message)
        return
    if done.status != "waiting":
        merchants.finish_refund(r.id, ok=done.status == "done", reference=done.reference, why=done.reason)


def sweep(limit: int = 200) -> dict[str, int]:
    now = timezone.now()
    n = {"checked": 0, "sent back": 0, "refunds": 0}
    for aid in PaymentAttempt.objects.filter(status=Status.WAITING, next_check_at__lte=now).values_list("id", flat=True)[:limit]:
        check(aid)
        n["checked"] += 1
    for aid in PaymentAttempt.objects.filter(status=Status.SURPLUS, next_check_at__lte=now).values_list("id", flat=True)[:limit]:
        send_back(aid)
        n["sent back"] += 1
    for rid in Refund.objects.filter(status=Refund.Status.PENDING, created_at__lte=now - timedelta(seconds=30)
                                     ).values_list("id", flat=True)[:limit]:
        send_refund(rid)
        n["refunds"] += 1
    return n


def choose_sandbox_outcome(attempt_id: uuid.UUID, outcome: str) -> PaymentAttempt:
    a = PaymentAttempt.objects.filter(id=attempt_id, connector="sandbox", status=Status.WAITING).first()
    if a is not None:
        a.state["outcome"] = outcome
        a.save(update_fields=["state"])
    return check(attempt_id, now=True)
