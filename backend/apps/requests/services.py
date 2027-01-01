"""Payment requests: "@alice asks @bob for 12.50 USD for lunch".

The payer sees the request in their inbox (and live, via `request.received`) and can pay it (biometric step-up
above the threshold; idempotent) or decline it. The requester can cancel while it is pending. Requests expire
after a TTL. To limit spam, each requester may have at most REQUEST_MAX_PENDING open requests.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import User
from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, Conflict, Forbidden, Gone, NotFound
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.requests.models import PaymentRequest

Status = PaymentRequest.Status


def out(r: PaymentRequest, viewer_id: uuid.UUID) -> dict[str, Any]:
    incoming = r.payer_id == viewer_id
    other = r.requester if incoming else r.payer
    return {"id": str(r.id), "direction": "incoming" if incoming else "outgoing",
            "counterparty": {"handle": other.handle, "display_name": other.display_name},
            "amount": r.amount, "currency": r.currency, "memo": r.memo, "status": r.status,
            "expires_at": r.expires_at.isoformat(), "created_at": r.created_at.isoformat(),
            "entry_id": str(r.paid_entry_id) if r.paid_entry_id else None,
            "bill_id": str(r.bill_id) if r.bill_id else None}


def expire_due(now: Any = None) -> int:
    return PaymentRequest.objects.filter(status=Status.PENDING, expires_at__lte=now or timezone.now()).update(
        status=Status.EXPIRED)


@transaction.atomic
def create(requester: User, payer: User, amount: int, currency: str, memo: str, ttl_seconds: int | None,
           bill: Any = None) -> PaymentRequest:
    cfg = settings.BILYON
    if payer.id == requester.id:
        raise BilyonError("You cannot request money from yourself", code="REQUEST_SELF")
    if amount <= 0:
        raise BilyonError("Amount must be positive", code="INVALID_AMOUNT")
    ttl = ttl_seconds or cfg["REQUEST_DEFAULT_TTL_SECONDS"]
    if not 300 <= ttl <= 30 * 24 * 3600:
        raise BilyonError("ttl_seconds must be between 5 minutes and 30 days", code="INVALID_TTL")
    expire_due()
    # Lock the requester row so the pending-count check cannot be raced.
    User.objects.select_for_update().filter(id=requester.id).first()
    if PaymentRequest.objects.filter(requester=requester, status=Status.PENDING).count() >= cfg["REQUEST_MAX_PENDING"]:
        raise BilyonError("Too many open requests; cancel some first", code="REQUEST_LIMIT")
    r = PaymentRequest.objects.create(requester=requester, payer=payer, amount=amount,
                                      currency=validate_currency(currency), memo=memo[:140], bill=bill,
                                      expires_at=timezone.now() + timedelta(seconds=ttl))
    publish(payer.id, "request.received", {"request_id": str(r.id), "from": requester.handle,
                                           "name": requester.display_name, "amount": amount,
                                           "currency": r.currency, "memo": r.memo})
    return r


def listing(user: User, direction: str | None, status: str | None, limit: int = 50) -> list[PaymentRequest]:
    expire_due()
    q = PaymentRequest.objects.select_related("requester", "payer")
    if direction == "incoming":
        q = q.filter(payer=user)
    elif direction == "outgoing":
        q = q.filter(requester=user)
    else:
        q = q.filter(Q(payer=user) | Q(requester=user))
    if status:
        q = q.filter(status=status.upper())
    return list(q.order_by("-created_at")[: max(1, min(limit, 200))])


def _lock(request_id: uuid.UUID, user: User) -> PaymentRequest:
    r = (PaymentRequest.objects.select_for_update().select_related("requester", "payer")
         .filter(id=request_id).filter(Q(payer=user) | Q(requester=user)).first())
    if r is None:
        raise NotFound("Request not found", code="REQUEST_NOT_FOUND")
    if r.status == Status.PENDING and r.expires_at <= timezone.now():
        r.status = Status.EXPIRED
        r.save(update_fields=["status"])
    return r


def _require_pending(r: PaymentRequest) -> None:
    if r.status == Status.EXPIRED:
        raise Gone("This request has expired", code="REQUEST_EXPIRED")
    if r.status != Status.PENDING:
        raise Conflict(f"Request is already {r.status.lower()}", code="REQUEST_NOT_PENDING")


def pay(user: User, request_id: uuid.UUID, idempotency_key: str) -> PaymentRequest:
    """Inside an atomic block (run_idempotent provides it)."""
    r = _lock(request_id, user)
    if r.payer_id != user.id:
        raise Forbidden("Only the payer can pay this request", code="REQUEST_FORBIDDEN")
    if r.status == Status.PAID:
        return r
    _require_pending(r)
    entry, _ = ledger.transfer(source=ledger.wallet(user.id, r.currency), destination=ledger.wallet(r.requester_id,
                               r.currency), amount=r.amount, kind="REQUEST_PAYMENT",
                               idempotency_key=f"request:{r.id}", metadata={"request_id": str(r.id), "memo": r.memo},
                               limit_payer=user.id)
    r.status, r.paid_entry, r.responded_at = Status.PAID, entry, timezone.now()
    r.save(update_fields=["status", "paid_entry", "responded_at"])
    publish(r.requester_id, "request.updated", {"request_id": str(r.id), "status": r.status,
                                                "bill_id": str(r.bill_id) if r.bill_id else None})
    return r


@transaction.atomic
def respond(user: User, request_id: uuid.UUID, action: str) -> PaymentRequest:
    r = _lock(request_id, user)
    if action == "decline":
        if r.payer_id != user.id:
            raise Forbidden("Only the payer can decline", code="REQUEST_FORBIDDEN")
        new_status, notify = Status.DECLINED, r.requester_id
    else:
        if r.requester_id != user.id:
            raise Forbidden("Only the requester can cancel", code="REQUEST_FORBIDDEN")
        new_status, notify = Status.CANCELLED, r.payer_id
    _require_pending(r)
    r.status, r.responded_at = new_status, timezone.now()
    r.save(update_fields=["status", "responded_at"])
    publish(notify, "request.updated", {"request_id": str(r.id), "status": r.status,
                                        "bill_id": str(r.bill_id) if r.bill_id else None})
    return r
