"""Bill payments and airtime (telebirr-style "Pay bills" / "Buy airtime").

The biller catalogue is code-defined; each biller talks to its provider through a `BillerAdapter`. The bundled
`SandboxAdapter` behaves like a real aggregator (deterministic customer names, amounts due, prepaid tokens and
failures for test accounts), so the whole flow can be built and tested without provider credentials. A production
adapter (an aggregator's API) implements the same two calls.

Money: customer wallet -> BILLER_SETTLEMENT (what Bilyon owes the providers; settled to them in bulk), in one
journal entry with the customer's limits and fraud rules, then the provider is called inside the same database
transaction (bounded by BILYON_BILLS_TIMEOUT_SECONDS):
  * accepted  -> SUCCEEDED with receipt / token
  * declined  -> the transaction rolls back: nothing is debited
  * unknown   -> (timeout, 5xx) the debit commits as PENDING; `reconcile_pending` (sweeper) asks the provider with
                 the same reference until it answers, then completes the payment or posts a refund entry
                 BILLER_SETTLEMENT -> wallet (REFUNDED). Payments still unknown after BILLS_PENDING_REVIEW_HOURS are
                 surfaced in the ops console, where staff can refund them (audited).

Sandbox test accounts: see `providers.SandboxAdapter`.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.bills import providers
from apps.bills.models import BillPayment, SavedBiller
from apps.bills.providers import BillerAdapter, ProviderPending, SandboxAdapter  # noqa: F401 (re-exported)
from apps.core.errors import BilyonError, NotFound
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import AccountKind

log = logging.getLogger("bilyon.bills")


@dataclass(frozen=True)
class Biller:
    code: str
    name: str
    category: str  # electricity | water | airtime | tv | internet
    kind: str  # prepaid (you choose the amount) | postpaid (we look up what you owe)
    account_label: str
    account_pattern: str
    min_amount: int = 500  # minor units
    max_amount: int = 2_000_000
    presets: tuple[int, ...] = field(default_factory=tuple)


BILLERS: dict[str, Biller] = {
    b.code: b
    for b in [
        Biller(
            "eeu_prepaid",
            "Ethiopian Electric Utility (prepaid)",
            "electricity",
            "prepaid",
            "Meter number",
            r"\d{11}",
            2_000,
            500_000,
            (5_000, 10_000, 25_000, 50_000),
        ),
        Biller(
            "eeu_postpaid",
            "Ethiopian Electric Utility (bill)",
            "electricity",
            "postpaid",
            "Contract account",
            r"\d{10}",
        ),
        Biller("aawsa", "Addis Ababa Water (AAWSA)", "water", "postpaid", "Customer number", r"\d{8,10}"),
        Biller(
            "ethio_airtime",
            "Ethio telecom airtime",
            "airtime",
            "prepaid",
            "Phone number",
            r"(09|\+2519)\d{8}",
            500,
            100_000,
            (1_000, 2_500, 5_000, 10_000),
        ),
        Biller(
            "safaricom_airtime",
            "Safaricom Ethiopia airtime",
            "airtime",
            "prepaid",
            "Phone number",
            r"(07|\+2517)\d{8}",
            500,
            100_000,
            (1_000, 2_500, 5_000, 10_000),
        ),
        Biller("ethio_internet", "Ethio telecom home internet", "internet", "postpaid", "Service number", r"\d{9,12}"),
        Biller(
            "dstv",
            "DStv Ethiopia",
            "tv",
            "prepaid",
            "Smartcard number",
            r"\d{10}",
            50_000,
            500_000,
            (69_900, 129_900, 249_900),
        ),
    ]
}


_adapter: BillerAdapter | None = None


def adapter() -> BillerAdapter:
    global _adapter
    if _adapter is None:
        _adapter = providers.from_settings()
    return _adapter


def set_adapter(a: BillerAdapter | None) -> None:
    global _adapter
    _adapter = a


def get_biller(code: str) -> Biller:
    b = BILLERS.get(code)
    if b is None:
        raise NotFound("Unknown biller", code="BILLER_NOT_FOUND")
    return b


def _account(b: Biller, account: str) -> str:
    acct = re.sub(r"[\s-]", "", account or "")
    if not re.fullmatch(b.account_pattern, acct):
        raise BilyonError(f"Check the {b.account_label.lower()}", code="BILL_ACCOUNT_INVALID")
    return acct


def catalog() -> list[dict[str, Any]]:
    if adapter().name == "off":
        return []
    return [
        {
            "code": b.code,
            "name": b.name,
            "category": b.category,
            "kind": b.kind,
            "account_label": b.account_label,
            "min_amount": b.min_amount,
            "max_amount": b.max_amount,
            "presets": list(b.presets),
            "currency": "ETB",
        }
        for b in BILLERS.values()
    ]


def lookup(code: str, account: str) -> dict[str, Any]:
    b = get_biller(code)
    acct = _account(b, account)
    return {"biller": code, "account_number": acct, **adapter().lookup(b, acct)}


def pay(user: User, code: str, account: str, amount: int, idem: str) -> BillPayment:
    b = get_biller(code)
    acct = _account(b, account)
    replay = BillPayment.objects.filter(user=user, entry__idempotency_key=f"bill:{user.id}:{idem}").first()
    if replay:
        return replay  # same Idempotency-Key: the original payment, never a second charge
    info = adapter().lookup(b, acct)
    if b.kind == "postpaid" and amount != info.get("amount_due"):
        raise BilyonError(
            "Pay the exact amount due", code="BILL_AMOUNT_MISMATCH", detail={"amount_due": info.get("amount_due")}
        )
    if not b.min_amount <= amount <= b.max_amount:
        raise BilyonError(
            "Amount out of range for this biller",
            code="BILL_AMOUNT_RANGE",
            detail={"min": b.min_amount, "max": b.max_amount},
        )
    with transaction.atomic():
        entry, created = ledger.transfer(
            source=ledger.wallet(user.id, "ETB"),
            destination=ledger.system(AccountKind.BILLER_SETTLEMENT, "ETB"),
            amount=amount,
            kind="BILL_PAYMENT",
            idempotency_key=f"bill:{user.id}:{idem}",
            limit_payer=user.id,
            description=f"{b.name} {acct}",
            metadata={
                "biller": b.code,
                "biller_name": b.name,
                "account": acct,
                "account_name": info.get("account_name", ""),
            },
        )
        if not created:
            return BillPayment.objects.get(entry=entry)
        bp = BillPayment(
            user=user,
            biller=b.code,
            account_number=acct,
            account_name=info.get("account_name", ""),
            amount=amount,
            entry=entry,
        )
        try:
            result = adapter().pay(b, acct, amount, str(entry.id))  # ProviderDeclined -> rollback, nothing debited
        except ProviderPending as exc:
            log.warning("bill %s pending at provider: %s", entry.id, exc)
            bp.status = BillPayment.Status.PENDING
            bp.save()
            publish(user.id, "bill.pending", {"bill_id": str(bp.id), "biller": b.name, "amount": amount}, notify=True)
            return bp
        _complete(bp, result, b)
    return bp


def _complete(bp: BillPayment, result: dict[str, Any], b: Biller) -> None:
    bp.status = BillPayment.Status.SUCCEEDED
    bp.receipt_no = result.get("receipt_no", "")
    bp.token = result.get("token", "")
    bp.units = result.get("units", "")
    bp.resolved_at = timezone.now()
    bp.save()
    publish(
        bp.user_id,
        "bill.paid",
        {
            "bill_id": str(bp.id),
            "biller": b.name,
            "amount": bp.amount,
            "receipt_no": bp.receipt_no,
            "token": bp.token or None,
        },
    )


def _refund(bp: BillPayment, reason: str) -> None:
    entry, _ = ledger.transfer(
        source=ledger.system(AccountKind.BILLER_SETTLEMENT, bp.currency),
        destination=ledger.wallet(bp.user_id, bp.currency),
        amount=bp.amount,
        kind="BILL_REFUND",
        idempotency_key=f"bill_refund:{bp.id}",
        description=f"Refund: {bp.biller} {bp.account_number}",
        metadata={"bill_id": str(bp.id), "reason": reason},
    )
    bp.status = BillPayment.Status.REFUNDED
    bp.refund_entry = entry
    bp.failure_reason = reason[:200]
    bp.resolved_at = timezone.now()
    bp.save()
    publish(
        bp.user_id,
        "bill.refunded",
        {"bill_id": str(bp.id), "biller": get_biller(bp.biller).name, "amount": bp.amount, "reason": reason},
        notify=True,
    )


def reconcile_pending(min_age_seconds: int = 30, limit: int = 100) -> dict[str, int]:
    """Ask the provider about every PENDING bill (oldest first). Safe to run concurrently (SKIP LOCKED)."""
    counts = {"succeeded": 0, "refunded": 0, "pending": 0}
    cutoff = timezone.now() - timedelta(seconds=min_age_seconds)
    ids = list(
        BillPayment.objects.filter(status=BillPayment.Status.PENDING, created_at__lte=cutoff)
        .order_by("created_at")
        .values_list("id", flat=True)[:limit]
    )
    for bill_id in ids:
        with transaction.atomic():
            bp = (
                BillPayment.objects.select_for_update(skip_locked=True)
                .filter(id=bill_id, status=BillPayment.Status.PENDING)
                .first()
            )
            if bp is None:
                continue
            b = get_biller(bp.biller)
            try:
                st = adapter().status(b, bp.account_number, str(bp.entry_id), bp.amount)
            except Exception:  # a broken provider must not stop the sweep
                log.exception("bill status check failed for %s", bp.id)
                st = {"state": "pending"}
            bp.status_checks += 1
            bp.last_checked_at = timezone.now()
            if st["state"] == "succeeded":
                _complete(bp, st, b)
                counts["succeeded"] += 1
            elif st["state"] == "failed":
                _refund(bp, st.get("reason") or "Rejected by the provider")
                counts["refunded"] += 1
            else:
                bp.save(update_fields=["status_checks", "last_checked_at"])
                counts["pending"] += 1
    return counts


def needs_review() -> Any:
    hours = settings.BILYON.get("BILLS_PENDING_REVIEW_HOURS", 24)
    return BillPayment.objects.filter(
        status=BillPayment.Status.PENDING, created_at__lte=timezone.now() - timedelta(hours=hours)
    ).select_related("user")


def staff_refund(staff: User, bill_id: Any, reason: str) -> BillPayment:
    """Ops: refund a payment the provider never confirmed (after checking with them out of band)."""
    from apps.compliance.services import audit, require_staff

    require_staff(staff)
    if len(reason.strip()) < 5:
        raise BilyonError("Give a reason", code="REASON_REQUIRED")
    with transaction.atomic():
        bp = BillPayment.objects.select_for_update().filter(id=bill_id).first()
        if bp is None:
            raise NotFound("Bill payment not found", code="NOT_FOUND")
        if bp.status != BillPayment.Status.PENDING:
            raise BilyonError("Only pending payments can be refunded here", code="BILL_NOT_PENDING")
        _refund(bp, f"Refunded by operations: {reason.strip()}")
        audit(staff, "bill.refund", "bill_payment", bp.id, amount=bp.amount, reason=reason.strip())
    return bp


def out(bp: BillPayment) -> dict[str, Any]:
    b = BILLERS.get(bp.biller)
    return {
        "id": str(bp.id),
        "biller": bp.biller,
        "biller_name": b.name if b else bp.biller,
        "category": b.category if b else "",
        "account_number": bp.account_number,
        "account_name": bp.account_name,
        "amount": bp.amount,
        "currency": bp.currency,
        "status": bp.status.lower(),
        "receipt_no": bp.receipt_no,
        "token": bp.token or None,
        "units": bp.units or None,
        "entry_id": str(bp.entry_id) if bp.entry_id else None,
        "refund_entry_id": str(bp.refund_entry_id) if bp.refund_entry_id else None,
        "failure_reason": bp.failure_reason or None,
        "resolved_at": bp.resolved_at.isoformat() if bp.resolved_at else None,
        "created_at": bp.created_at.isoformat(),
    }


def save(user: User, code: str, account: str, nickname: str) -> SavedBiller:
    b = get_biller(code)
    acct = _account(b, account)
    obj, _ = SavedBiller.objects.update_or_create(
        user=user, biller=code, account_number=acct, defaults={"nickname": nickname[:40]}
    )
    return obj


def saved_out(s: SavedBiller) -> dict[str, Any]:
    b = BILLERS.get(s.biller)
    return {
        "id": str(s.id),
        "biller": s.biller,
        "biller_name": b.name if b else s.biller,
        "category": b.category if b else "",
        "account_number": s.account_number,
        "nickname": s.nickname,
    }
