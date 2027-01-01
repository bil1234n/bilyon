"""Transaction history: keyset (cursor) pagination, filters, counterparty enrichment, and entry detail.

Keyset pagination on (entry.created_at, posting.id) is stable under concurrent inserts and stays fast at any
depth, unlike OFFSET. The cursor is an opaque base64url token.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from django.db.models import Q

from apps.core.crypto.tokens import b64u, b64u_decode
from apps.core.errors import BilyonError, NotFound
from apps.ledger.models import JournalEntry, Posting

PAYMENT_KINDS = {"P2P", "FX_TRANSFER", "GESTURE_FLICK", "GESTURE_GRAB", "LINK_CLAIM", "MINIAPP_PAYMENT",
                 "SPLIT_PAYMENT", "REQUEST_PAYMENT", "OFFLINE_SETTLE", "MERCHANT_PAYMENT", "MERCHANT_REFUND",
                 "BILL_PAYMENT", "BILL_REFUND", "ADJUSTMENT", "DISPUTE_HOLD", "DISPUTE_RELEASE", "CASH_IN",
                 "CASHOUT_HOLD", "CASHOUT_RELEASE", "PAYMENT_HOLD", "PAYMENT_HOLD_RELEASED", "BULK_PAYOUT_PAID",
                 "TOP_UP", "BANK_TRANSFER", "BANK_TRANSFER_RETURNED"}
BETWEEN_PEOPLE = {"P2P", "FX_TRANSFER", "GESTURE_FLICK", "GESTURE_GRAB", "SPLIT_PAYMENT", "REQUEST_PAYMENT",
                  "OFFLINE_SETTLE"}
MERCHANT_KINDS = {"MERCHANT_PAYMENT", "MERCHANT_REFUND", "MERCHANT_PAYOUT", "EXTERNAL_PAYMENT", "GUEST_PAYMENT",
                  "PAYMENT_HOLD", "PAYMENT_HOLD_RELEASED", "BULK_PAYOUT", "BULK_PAYOUT_PAID", "BULK_PAYOUT_RETURNED"}


def _encode_cursor(p: Posting) -> str:
    return b64u(json.dumps([p.entry.created_at.isoformat(), p.id]).encode())


def _decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        ts, pid = json.loads(b64u_decode(cursor))
        return datetime.fromisoformat(ts), int(pid)
    except Exception as exc:  # noqa: BLE001
        raise BilyonError("Invalid cursor", code="INVALID_CURSOR") from exc


def counterparties(entry_ids: list[uuid.UUID], user_id: uuid.UUID) -> dict[uuid.UUID, dict[str, str]]:
    """For each entry, the other human involved (if any)."""
    out: dict[uuid.UUID, dict[str, str]] = {}
    rows = (Posting.objects.filter(entry_id__in=entry_ids, account__owner__isnull=False)
            .exclude(account__owner_id=user_id).select_related("account__owner"))
    for p in rows:
        o = p.account.owner
        out.setdefault(p.entry_id, {"user_id": str(o.id), "handle": o.handle, "display_name": o.display_name})
    return out


def _meta_for(p: Posting) -> dict[str, Any]:
    """What a shop pays us, and how it was asked for, is the shop's business, not its customer's."""
    md = p.entry.metadata
    if p.entry.kind in MERCHANT_KINDS and p.account.kind == "USER_WALLET":
        return {k: v for k, v in md.items() if k not in ("fee", "request_key", "shares")}
    return md


def item(p: Posting, cp: dict[str, str] | None) -> dict[str, Any]:
    m = p.entry.metadata.get("merchant") if p.entry.kind in MERCHANT_KINDS else None
    if m and p.account.kind == "USER_WALLET" and p.entry.kind != "MERCHANT_PAYOUT":
        # The customer sees the business, not the owner's personal handle.
        cp = {"handle": m.get("short_code", ""), "display_name": m.get("name", ""), "merchant": True}
    elif p.entry.kind == "BILL_PAYMENT":
        md = p.entry.metadata
        cp = {"handle": md.get("account", ""), "display_name": md.get("biller_name", "Bill payment"), "biller": True}
    elif p.entry.kind in ("CASH_IN", "CASH_OUT") and p.entry.metadata.get("agent"):
        ag = p.entry.metadata["agent"]
        cp = {"handle": ag.get("code", ""), "display_name": f"Agent {ag.get('name', '')}", "agent": True}
    elif p.entry.kind in ("CASHOUT_HOLD", "CASHOUT_RELEASE"):
        cp = {"handle": "", "display_name": "Cash out code" if p.entry.kind == "CASHOUT_HOLD" else "Cash out refunded",
              "agent": True}
    elif p.entry.kind == "BILL_REFUND":
        cp = {"handle": "", "display_name": p.entry.description or "Bill refund", "biller": True}
    elif m and p.entry.kind in ("MERCHANT_PAYMENT", "GUEST_PAYMENT") and p.entry.metadata.get("customer"):
        cp = cp or {"handle": p.entry.metadata["customer"], "display_name": p.entry.metadata["customer"]}
    elif p.entry.kind == "EXTERNAL_PAYMENT":
        cp = {"handle": p.entry.metadata.get("method", ""), "display_name": p.entry.metadata.get("payer", "")}
    elif p.entry.kind == "MINIAPP_PAYMENT" and p.amount < 0:  # they bought from the shop, not from its owner
        cp = {"handle": "", "display_name": p.entry.metadata.get("app_name", "Mini-app"), "app": True}
    elif p.entry.kind == "TOP_UP":
        cp = {"handle": p.entry.metadata.get("payer", ""), "display_name": p.entry.metadata.get("method_name", ""),
              "bank": True}
    elif p.entry.kind in ("BANK_TRANSFER", "BANK_TRANSFER_RETURNED"):
        md = p.entry.metadata
        cp = {"handle": f"{md.get('bank_name', '')} {md.get('account', '')}", "display_name": md.get("to", ""), "bank": True}
    elif p.entry.kind in ("BULK_PAYOUT", "BULK_PAYOUT_RETURNED"):
        cp = {"handle": "", "display_name": p.entry.metadata.get("title", "")}
    return {"id": p.id, "entry_id": str(p.entry_id), "kind": p.entry.kind, "account_kind": p.account.kind,
            "amount": p.amount, "currency": p.currency, "direction": "in" if p.amount > 0 else "out",
            "counterparty": cp, "created_at": p.entry.created_at.isoformat(), "meta": _meta_for(p)}


def page(user_id: uuid.UUID, *, limit: int = 50, cursor: str | None = None, currency: str | None = None,
         direction: str | None = None, kind: str | None = None, wallet_only: bool = False) -> dict[str, Any]:
    limit = max(1, min(limit, 200))
    q = Posting.objects.select_related("entry", "account").filter(account__owner_id=user_id)
    if currency:
        q = q.filter(currency=currency.upper())
    if direction == "in":
        q = q.filter(amount__gt=0)
    elif direction == "out":
        q = q.filter(amount__lt=0)
    if kind:
        q = q.filter(entry__kind=kind.upper())
    if wallet_only:
        q = q.filter(account__kind="USER_WALLET")
    if cursor:
        ts, pid = _decode_cursor(cursor)
        q = q.filter(Q(entry__created_at__lt=ts) | Q(entry__created_at=ts, id__lt=pid))
    rows = list(q.order_by("-entry__created_at", "-id")[: limit + 1])
    more = len(rows) > limit
    rows = rows[:limit]
    cps = counterparties([p.entry_id for p in rows], user_id)
    return {"items": [item(p, cps.get(p.entry_id)) for p in rows],
            "next_cursor": _encode_cursor(rows[-1]) if more and rows else None}


def _progress(entry: JournalEntry) -> str:
    """Has it really finished? A transfer to a bank leaves the wallet before it arrives there."""
    if entry.kind == "BANK_TRANSFER":
        from apps.settlements.models import BankTransfer

        status = BankTransfer.objects.filter(entry=entry).values_list("status", flat=True).first()
        return {"PAID": "done", "RETURNED": "returned"}.get(status or "", "on_the_way")
    return "done"


def detail(user_id: uuid.UUID, entry_id: uuid.UUID) -> dict[str, Any]:
    entry = JournalEntry.objects.filter(id=entry_id, postings__account__owner_id=user_id).distinct().first()
    if entry is None:
        raise NotFound("Transaction not found", code="TRANSACTION_NOT_FOUND")
    mine = list(entry.postings.select_related("account", "entry").filter(account__owner_id=user_id).order_by("id"))
    wallet = next((p for p in mine if p.account.kind == "USER_WALLET"), mine[0])
    cp = item(wallet, counterparties([entry.id], user_id).get(entry.id))["counterparty"]
    return {"entry_id": str(entry.id), "kind": entry.kind, "created_at": entry.created_at.isoformat(),
            "counterparty": cp, "meta": _meta_for(wallet), "progress": _progress(entry),
            "legs": [{"account_kind": p.account.kind, "amount": p.amount, "currency": p.currency} for p in mine]}
