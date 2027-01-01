"""Split a bill: one person paid, everybody else is asked for their share.

A bill is a set of ordinary money requests that belong together, so paying a share goes through the same checks,
limits and PIN as any other request. The owner sees who has paid, can remind the rest once every few hours, and can
take somebody off the bill when they settled in cash.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, NotFound
from apps.events.publisher import publish
from apps.requests import services as requests_svc
from apps.requests.models import PaymentRequest
from apps.split.models import SplitBill

MAX_PEOPLE = 20
REMIND_EVERY = timedelta(hours=6)
STATUS = {"PENDING": "waiting", "PAID": "paid", "DECLINED": "declined", "CANCELLED": "removed", "EXPIRED": "expired"}


def shares(total: int, fixed: list[int | None], include_owner: bool) -> tuple[list[int], int]:
    """What each person owes and what is left for the owner. `None` means "an equal part of whatever is left".
    Santims that don't divide go to the owner, or to the first people if the owner isn't sharing the cost."""
    rest = total - sum(x for x in fixed if x is not None)
    equal = [i for i, x in enumerate(fixed) if x is None]
    parts = len(equal) + (1 if include_owner else 0)
    if rest < 0 or (parts and rest < parts) or any(x is not None and x <= 0 for x in fixed):
        raise BilyonError("The shares don't add up to the bill", code="SPLIT_INVALID")
    if not include_owner and not equal and rest:
        raise BilyonError("The shares don't add up to the bill", code="SPLIT_INVALID")
    each, extra = divmod(rest, parts) if parts else (0, rest)
    out = [each if x is None else x for x in fixed]
    if not include_owner:
        for i in equal[:extra]:
            out[i] += 1
    return out, total - sum(out)


@transaction.atomic
def create(owner: User, total: int, currency: str, memo: str, people: list[dict[str, Any]], include_owner: bool = True
           ) -> SplitBill:
    if not 1 <= len(people) <= MAX_PEOPLE:
        raise BilyonError(f"Choose between 1 and {MAX_PEOPLE} people", code="SPLIT_PEOPLE")
    handles = [str(p["handle"]).lstrip("@").lower() for p in people]
    if len(set(handles)) != len(handles):
        raise BilyonError("Somebody is on the bill twice", code="SPLIT_PEOPLE")
    found = {u.handle: u for u in User.objects.filter(handle__in=handles, is_active=True)}
    missing = [h for h in handles if h not in found]
    if missing:
        raise NotFound(f"@{missing[0]} was not found", code="USER_NOT_FOUND")
    if owner.handle in found:
        raise BilyonError("You're already on the bill", code="REQUEST_SELF")
    owed, _ = shares(total, [p.get("amount") for p in people], include_owner)
    bill = SplitBill.objects.create(owner=owner, total_amount=total, currency=validate_currency(currency),
                                    memo=memo.strip()[:140])
    for handle, amount in zip(handles, owed, strict=True):
        requests_svc.create(owner, found[handle], amount, bill.currency, bill.memo or "Your share of the bill",
                            7 * 24 * 3600, bill=bill)
    return bill


def out(bill: SplitBill) -> dict[str, Any]:
    rows = list(bill.shares.select_related("payer").order_by("created_at", "id"))
    asked = sum(r.amount for r in rows if r.status != PaymentRequest.Status.CANCELLED)
    paid = sum(r.amount for r in rows if r.status == PaymentRequest.Status.PAID)
    return {
        "id": str(bill.id), "total_amount": bill.total_amount, "currency": bill.currency, "memo": bill.memo,
        "created_at": bill.created_at.isoformat(), "asked": asked, "collected": paid,
        "own_share": bill.total_amount - sum(r.amount for r in rows),
        "settled": all(r.status in (PaymentRequest.Status.PAID, PaymentRequest.Status.CANCELLED) for r in rows),
        "can_remind_at": (bill.reminded_at + REMIND_EVERY).isoformat() if bill.reminded_at else None,
        "people": [{"request_id": str(r.id), "handle": r.payer.handle, "name": r.payer.display_name, "amount": r.amount,
                    "status": STATUS[r.status]} for r in rows]}


def _mine(owner: User, bill_id: uuid.UUID) -> SplitBill:
    bill = SplitBill.objects.filter(id=bill_id, owner=owner).first()
    if bill is None:
        raise NotFound("Bill not found", code="SPLIT_NOT_FOUND")
    return bill


def view(owner: User, bill_id: uuid.UUID) -> dict[str, Any]:
    requests_svc.expire_due()
    return out(_mine(owner, bill_id))


def listing(owner: User, limit: int = 20) -> list[dict[str, Any]]:
    requests_svc.expire_due()
    return [out(b) for b in SplitBill.objects.filter(owner=owner).prefetch_related("shares__payer")[:limit]]


@transaction.atomic
def remind(owner: User, bill_id: uuid.UUID) -> dict[str, Any]:
    bill = SplitBill.objects.select_for_update().filter(id=bill_id, owner=owner).first()
    if bill is None:
        raise NotFound("Bill not found", code="SPLIT_NOT_FOUND")
    now = timezone.now()
    if bill.reminded_at and bill.reminded_at + REMIND_EVERY > now:
        raise BilyonError("You reminded them a short while ago", code="SPLIT_REMINDED")
    waiting = list(bill.shares.filter(status=PaymentRequest.Status.PENDING, expires_at__gt=now))
    if not waiting:
        raise BilyonError("Nobody is left to remind", code="SPLIT_SETTLED")
    bill.reminded_at = now
    bill.save(update_fields=["reminded_at"])
    for r in waiting:
        publish(r.payer_id, "request.reminder", {"request_id": str(r.id), "from": owner.display_name,
                                                 "amount": r.amount, "currency": r.currency, "memo": r.memo})
    return out(bill)
