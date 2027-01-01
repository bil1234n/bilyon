"""Customer disputes on merchant payments (PayPal Resolution Center / Stripe disputes, for a wallet).

Lifecycle:
    customer opens (within DISPUTE_WINDOW_DAYS of paying) -> NEEDS_RESPONSE, merchant has DISPUTE_RESPONSE_DAYS
      merchant accepts                     -> LOST     (customer refunded)
      merchant responds with evidence      -> UNDER_REVIEW -> operations decide -> WON | LOST
      deadline passes with no response     -> LOST     (sweeper)
      customer withdraws while open        -> WITHDRAWN

Money: opening moves the disputed amount from the merchant's balance into DISPUTE_HOLD, so it can't be paid out
while the case is open. If the balance is short, only what is there is held (`held_amount`). Resolution is one
balanced journal entry:
    merchant wins / withdrawn:  DISPUTE_HOLD -held            -> MERCHANT_BALANCE +held
    customer wins:              DISPUTE_HOLD -held, MERCHANT_BALANCE -shortfall (what it has *now*),
                                ADJUSTMENTS -rest (recorded platform loss) -> customer wallet +amount
A won dispute counts toward the payment's refunded amount, so it can never be refunded twice.
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound
from apps.disputes.models import Dispute
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountKind
from apps.ledger.services import Leg
from apps.merchants import webhooks
from apps.merchants.models import Merchant, Payment

Status = Dispute.Status
REASONS = {k: str(v) for k, v in Dispute.Reason.choices}
EVIDENCE_FIELDS = ("tracking_number", "delivered_on", "receipt_reference", "refund_policy", "customer_contact")


def open_amount(payment: Payment) -> int:
    return sum(Dispute.objects.filter(payment=payment, status__in=Dispute.OPEN).values_list("amount", flat=True))


def _number() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "DP-" + "".join(secrets.choice(alphabet) for _ in range(8))


def _date(dt: Any) -> str:
    local = timezone.localtime(dt)
    return f"{local:%b} {local.day}, {local.year}"  # "%-d" doesn't exist on Windows


def out(d: Dispute, audience: str = "merchant") -> dict[str, Any]:
    p = d.payment
    data = {
        "id": str(d.id),
        "number": d.number,
        "status": d.status.lower(),
        "amount": d.amount,
        "currency": d.currency,
        "reason": d.reason.lower(),
        "reason_label": REASONS[d.reason],
        "customer_note": d.customer_note,
        "merchant_response": d.merchant_response or None,
        "evidence": d.merchant_evidence,
        "respond_by": d.respond_by.isoformat(),
        "responded_at": d.responded_at.isoformat() if d.responded_at else None,
        "resolution_note": d.resolution_note or None,
        "created_at": d.created_at.isoformat(),
        "resolved_at": d.resolved_at.isoformat() if d.resolved_at else None,
        "payment": {
            "id": str(p.id),
            "ref_id": p.ref_id,
            "tx_ref": p.tx_ref,
            "amount": p.amount,
            "title": p.title,
            "paid_at": p.paid_at.isoformat() if p.paid_at else None,
        },
        "merchant": {"name": d.merchant.name, "short_code": d.merchant.short_code},
    }
    if audience == "merchant":
        data["customer"] = {"name": d.customer.display_name, "handle": d.customer.handle}
        data["held_amount"] = d.held_amount
    return data


def _notify_both(d: Dispute, name: str, extra: dict[str, Any]) -> None:
    base = {
        "dispute_id": str(d.id),
        "number": d.number,
        "amount": d.amount,
        "currency": d.currency,
        "merchant": d.merchant.name,
    }
    publish(d.customer_id, name, {**base, **extra, "audience": "customer"}, notify=True)
    publish(d.merchant.owner_id, name, {**base, **extra, "audience": "merchant"}, notify=True)


def open_dispute(customer: User, payment_id: Any, reason: str, note: str, amount: int | None = None) -> Dispute:
    reason = (reason or "").upper()
    if reason not in REASONS:
        raise BilyonError("Choose a reason", code="DISPUTE_REASON_INVALID", detail={"reasons": list(REASONS)})
    note = (note or "").strip()
    if len(note) < 10:
        raise BilyonError("Tell us what happened (at least 10 characters)", code="DISPUTE_NOTE_REQUIRED")
    cfg = settings.BILYON
    with transaction.atomic():
        p = (
            Payment.objects.select_for_update(of=("self",))
            .select_related("merchant")
            .filter(id=payment_id, customer=customer, livemode=True)
            .first()
        )
        if p is None:
            raise NotFound("Payment not found", code="PAYMENT_NOT_FOUND")
        if p.status != Payment.Status.SUCCEEDED or p.paid_at is None:
            raise Conflict("Only completed payments can be disputed", code="NOT_DISPUTABLE")
        if timezone.now() - p.paid_at > timedelta(days=cfg["DISPUTE_WINDOW_DAYS"]):
            raise Conflict(
                f"Payments can be disputed within {cfg['DISPUTE_WINDOW_DAYS']} days", code="DISPUTE_WINDOW_CLOSED"
            )
        if Dispute.objects.filter(payment=p).exclude(status=Status.WITHDRAWN).exists():
            raise Conflict("This payment has already been disputed", code="DISPUTE_ALREADY_OPEN")
        disputable = p.amount - p.amount_refunded
        amt = disputable if amount is None else int(amount)
        if amt <= 0 or amt > disputable:
            raise BilyonError(
                "Amount must be between 1 and what wasn't refunded",
                code="INVALID_DISPUTE_AMOUNT",
                detail={"disputable": disputable},
            )
        m = p.merchant
        bal = ledger.get_or_create_account(m.owner_id, AccountKind.MERCHANT_BALANCE, p.currency)
        bal = Account.objects.select_for_update().get(id=bal.id)
        held = min(amt, max(bal.balance, 0))
        d = Dispute(
            number=_number(),
            payment=p,
            merchant=m,
            customer=customer,
            amount=amt,
            currency=p.currency,
            held_amount=held,
            reason=reason,
            customer_note=note[:1000],
            respond_by=timezone.now() + timedelta(days=cfg["DISPUTE_RESPONSE_DAYS"]),
        )
        try:
            with transaction.atomic():
                d.save()
        except IntegrityError as exc:  # concurrent second dispute on the same payment
            raise Conflict("This payment already has an open dispute", code="DISPUTE_ALREADY_OPEN") from exc
        if held:
            d.hold_entry, _ = ledger.transfer(
                source=bal,
                destination=ledger.system(AccountKind.DISPUTE_HOLD, p.currency),
                amount=held,
                kind="DISPUTE_HOLD",
                idempotency_key=f"dispute_hold:{d.id}",
                description=f"Dispute {d.number}",
                metadata={"dispute_id": str(d.id), "payment_id": str(p.id), "ref_id": p.ref_id},
            )
            d.save(update_fields=["hold_entry"])
        webhooks.emit(m, "dispute.created", out(d))
        publish(
            m.owner_id,
            "dispute.created",
            {
                "dispute_id": str(d.id),
                "number": d.number,
                "amount": amt,
                "currency": p.currency,
                "customer": customer.display_name,
                "reason_label": REASONS[reason],
                "respond_by": _date(d.respond_by),
            },
            notify=True,
        )
    return d


def _locked(dispute_id: Any) -> Dispute:
    d = (
        Dispute.objects.select_for_update(of=("self",))
        .select_related("payment", "merchant", "customer")
        .filter(id=dispute_id)
        .first()
    )
    if d is None:
        raise NotFound("Dispute not found", code="DISPUTE_NOT_FOUND")
    return d


def _resolve(d: Dispute, outcome: str, note: str, staff: User | None = None) -> None:
    """outcome: 'merchant' (WON), 'customer' (LOST) or 'withdrawn'. Caller holds the row lock."""
    if not d.is_open:
        raise Conflict("This dispute is already closed", code="DISPUTE_CLOSED")
    hold = ledger.system(AccountKind.DISPUTE_HOLD, d.currency)
    bal = ledger.get_or_create_account(d.merchant.owner_id, AccountKind.MERCHANT_BALANCE, d.currency)
    if outcome in ("merchant", "withdrawn"):
        if d.held_amount:
            d.resolve_entry, _ = ledger.transfer(
                source=hold,
                destination=bal,
                amount=d.held_amount,
                kind="DISPUTE_RELEASE",
                idempotency_key=f"dispute_resolve:{d.id}",
                description=f"Dispute {d.number} released",
                metadata={"dispute_id": str(d.id), "outcome": outcome},
            )
        d.status = Status.WON if outcome == "merchant" else Status.WITHDRAWN
    else:
        shortfall = d.amount - d.held_amount
        bal_now = Account.objects.select_for_update().get(id=bal.id).balance
        from_merchant = min(shortfall, max(bal_now, 0))
        loss = shortfall - from_merchant
        legs = [Leg(ledger.wallet(d.customer_id, d.currency).id, d.amount, d.currency)]
        if d.held_amount:
            legs.append(Leg(hold.id, -d.held_amount, d.currency))
        if from_merchant:
            legs.append(Leg(bal.id, -from_merchant, d.currency))
        if loss:
            legs.append(Leg(ledger.system(AccountKind.ADJUSTMENTS, d.currency).id, -loss, d.currency))
        d.resolve_entry, _ = ledger.post_entry(
            kind="DISPUTE_RELEASE",
            legs=legs,
            idempotency_key=f"dispute_resolve:{d.id}",
            description=f"Dispute {d.number}: refund from {d.merchant.name}",
            metadata={
                "dispute_id": str(d.id),
                "outcome": "customer",
                "platform_loss": loss,
                "merchant": {"name": d.merchant.name, "short_code": d.merchant.short_code},
            },
        )
        d.platform_loss = loss
        d.status = Status.LOST
        p = Payment.objects.select_for_update(of=("self",)).get(id=d.payment_id)
        p.amount_refunded = min(p.amount, p.amount_refunded + d.amount)
        p.save(update_fields=["amount_refunded"])
    d.resolution_note = note[:300]
    d.decided_by = staff
    d.resolved_at = timezone.now()
    d.save()
    webhooks.emit(d.merchant, "dispute.closed", out(d))
    _notify_both(d, "dispute.resolved", {"outcome": outcome, "note": note[:120]})


# --- customer ------------------------------------------------------------------------------------------------------
def withdraw(customer: User, dispute_id: Any) -> Dispute:
    with transaction.atomic():
        d = _locked(dispute_id)
        if d.customer_id != customer.id:
            raise NotFound("Dispute not found", code="DISPUTE_NOT_FOUND")
        _resolve(d, "withdrawn", "Withdrawn by the customer")
    return d


# --- merchant ------------------------------------------------------------------------------------------------------
def _for_merchant(m: Merchant, dispute_id: Any) -> Dispute:
    d = _locked(dispute_id)
    if d.merchant_id != m.id:
        raise NotFound("Dispute not found", code="DISPUTE_NOT_FOUND")
    return d


def accept(m: Merchant, dispute_id: Any) -> Dispute:
    with transaction.atomic():
        d = _for_merchant(m, dispute_id)
        _resolve(d, "customer", "Accepted by the business")
    return d


def respond(m: Merchant, dispute_id: Any, response: str, evidence: dict[str, Any] | None = None) -> Dispute:
    response = (response or "").strip()
    if len(response) < 20:
        raise BilyonError("Explain your side (at least 20 characters)", code="DISPUTE_RESPONSE_REQUIRED")
    with transaction.atomic():
        d = _for_merchant(m, dispute_id)
        if d.status != Status.NEEDS_RESPONSE:
            raise Conflict("This dispute is not waiting for a response", code="DISPUTE_NOT_AWAITING_RESPONSE")
        if timezone.now() > d.respond_by:
            raise Conflict("The response deadline has passed", code="DISPUTE_DEADLINE_PASSED")
        d.merchant_response = response[:2000]
        d.merchant_evidence = {k: str(v)[:200] for k, v in (evidence or {}).items() if k in EVIDENCE_FIELDS and v}
        d.status = Status.UNDER_REVIEW
        d.responded_at = timezone.now()
        d.save()
        webhooks.emit(m, "dispute.updated", out(d))
        publish(
            d.customer_id,
            "dispute.updated",
            {
                "dispute_id": str(d.id),
                "merchant": m.name,
                "message": "The business responded. Bilyon will review both sides and decide.",
            },
            notify=True,
        )
    return d


# --- operations & sweeper ----------------------------------------------------------------------------------------
def decide(staff: User, dispute_id: Any, outcome: str, note: str) -> Dispute:
    from apps.compliance.services import audit, require_staff

    require_staff(staff)
    if outcome not in ("merchant", "customer"):
        raise BilyonError("Outcome must be merchant or customer", code="INVALID_OUTCOME")
    if len((note or "").strip()) < 5:
        raise BilyonError("Write the reason for the decision", code="REASON_REQUIRED")
    with transaction.atomic():
        d = _locked(dispute_id)
        if d.customer_id == staff.id or d.merchant.owner_id == staff.id:
            raise Forbidden("You can't decide a dispute you're part of", code="CONFLICT_OF_INTEREST")
        _resolve(d, outcome, note.strip(), staff)
        audit(staff, "dispute.decide", "dispute", d.id, outcome=outcome, note=note.strip(), amount=d.amount)
    return d


def expire_unanswered(now: Any = None) -> int:
    """Disputes past their deadline without a merchant response are decided for the customer."""
    now = now or timezone.now()
    n = 0
    for dispute_id in Dispute.objects.filter(status=Status.NEEDS_RESPONSE, respond_by__lt=now).values_list(
        "id", flat=True
    )[:200]:
        with transaction.atomic():
            d = (
                Dispute.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("payment", "merchant", "customer")
                .filter(id=dispute_id, status=Status.NEEDS_RESPONSE)
                .first()
            )
            if d is None:
                continue
            _resolve(d, "customer", "The business didn't respond before the deadline")
            n += 1
    return n
