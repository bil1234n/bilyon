"""Filling your own wallet from telebirr, M-PESA or a card.

The same rules as for a checkout: nothing is credited until the provider confirms the exact amount, and money that can't
be kept goes back. Cards need a checked ID first, because a stolen card is the usual way into a wallet.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.compliance.services import limits_for
from apps.core.errors import BilyonError, Conflict, Forbidden
from apps.core.throttle import hit
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import AccountKind
from apps.ledger.services import Leg
from apps.methods import catalog, services
from apps.methods.models import PaymentAttempt

Status = PaymentAttempt.Status
MINIMUM = 1_000
MAX_OPEN = 3
_KEYS = uuid.UUID("5a2f0c1e-6d0b-4f0e-9a51-1d6b2f3c7e10")


def fee(method: str, amount: int) -> int:
    """On top of what reaches the wallet, rounded up to a whole birr (M-PESA takes nothing else)."""
    bps = int(settings.BILYON["TOPUP_FEE_BPS"].get(method, 0))
    return -(-amount * bps // 1_000_000) * 100


def _used_today(user: User) -> int:
    now = timezone.now()
    counted = Q(status=Status.PAID, created_at__gte=now - timedelta(hours=24)) | Q(
        status=Status.WAITING, created_at__gte=now - timedelta(minutes=30))
    return PaymentAttempt.objects.filter(counted, user=user).aggregate(n=Sum(F("amount") - F("fee")))["n"] or 0


def _locked(user: User, method: str) -> str:
    return "Check your ID first, then you can use a card" if method == "card" and user.kyc_level < 1 else ""


def overview(user: User) -> dict[str, Any]:
    most = limits_for(user.kyc_level)
    own = user.phone or ""
    return {
        "minimum": MINIMUM, "maximum": most["single"], "left_today": max(0, most["daily"] - _used_today(user)),
        "ways": [{"code": m.code, "name": m.name, "hint": m.hint, "needs_phone": m.needs_phone,
                  "own_number": bool(m.prefixes and own.startswith("+251") and own[4:5] in m.prefixes),
                  "fee_bps": int(settings.BILYON["TOPUP_FEE_BPS"].get(m.code, 0)), "test": catalog.mode(m.code) == "sandbox",
                  "locked": _locked(user, m.code) or None}
                 for m in catalog.METHODS.values() if catalog.mode(m.code) != "off"],
        "recent": [out(a) for a in PaymentAttempt.objects.filter(user=user)[:10]]}


def start(user: User, method: str, amount: int, phone: str, key: str) -> PaymentAttempt:
    """`key` is the app's idempotency key: asking twice gives the same top-up, not two."""
    kind = catalog.METHODS[method]
    pk = uuid.uuid5(_KEYS, f"{user.id}:{key}")
    if prior := PaymentAttempt.objects.filter(id=pk).first():
        return _same(prior, method, amount)
    if catalog.mode(method) == "off":
        raise BilyonError(f"Adding money with {kind.name} isn't available yet", code="METHOD_NOT_OFFERED")
    if user.frozen_at is not None:
        raise Forbidden("Your account is on hold, so no money can come in this way", code="ACCOUNT_FROZEN")
    if why := _locked(user, method):
        raise Forbidden(why, code="KYC_REQUIRED")
    most = limits_for(user.kyc_level)
    if amount < MINIMUM or amount % 100:
        raise BilyonError("Add 10 birr or more, in whole birr", code="AMOUNT_NOT_WHOLE")
    left = max(0, min(most["single"], most["daily"] - _used_today(user)))
    if amount > left:
        raise BilyonError(f"You can add up to {left / 100:,.0f} birr now", code="LIMIT_EXCEEDED", status_code=422,
                          detail={"max": left, "can_upgrade": user.kyc_level < 2})
    if kind.needs_phone:
        phone = services.their_number(kind, phone or user.phone or "")
        hit(f"mpesa:{phone[-9:]}", 6, 3600, "That number got a lot of requests. Try again in an hour.")
    else:
        phone = ""
    hit(f"topup:{user.id}", 20, 3600, "That's a lot of tries. Wait an hour, or use another way to add money.")
    if PaymentAttempt.objects.filter(user=user, status=Status.WAITING,
                                     created_at__gte=timezone.now() - timedelta(minutes=30)).count() >= MAX_OPEN:
        raise Conflict("Finish the top-ups you already started first", code="TOP_UP_OPEN")
    extra = fee(method, amount)
    try:
        with transaction.atomic():
            a = PaymentAttempt.objects.create(
                id=pk, user=user, method=method, connector=catalog.mode(method), phone=phone, reference=services.reference(),
                amount=amount + extra, fee=extra, currency="ETB", next_check_at=timezone.now() + timedelta(seconds=3))
    except IntegrityError:
        return _same(PaymentAttempt.objects.get(id=pk), method, amount)
    return services.open_at_provider(a)


def _same(a: PaymentAttempt, method: str, amount: int) -> PaymentAttempt:
    if (a.method, a.amount - a.fee) != (method, amount):
        raise Conflict("Idempotency-Key reused with a different request", code="IDEMPOTENCY_KEY_REUSED")
    return a


def arrived(a: PaymentAttempt, payer: str, right: bool) -> None:
    """The provider says the money is there. `a` is locked and `received` is set."""
    u = User.objects.get(id=a.user_id)
    if not (right and u.is_active):
        a.status, a.next_check_at = Status.SURPLUS, timezone.now()
        a.reason = "The amount was wrong" if not right else "The wallet is closed"
        a.save()
        transaction.on_commit(lambda: services.send_back(a.id))
        return
    name, added = catalog.METHODS[a.method].name, a.amount - a.fee
    legs = [Leg(ledger.system(AccountKind.FUNDING, a.currency).id, -a.amount, a.currency),
            Leg(ledger.wallet(u.id, a.currency).id, added, a.currency)]
    if a.fee:
        legs.append(Leg(ledger.system(AccountKind.FEE_REVENUE, a.currency).id, a.fee, a.currency))
    a.entry, _ = ledger.post_entry(kind="TOP_UP", legs=legs, idempotency_key=f"topup:{a.id}",
                                   description=f"Added from {name}", metadata={
                                       "method": a.method, "method_name": name, "payer": payer, "fee": a.fee,
                                       "reference": a.provider_ref or a.reference})
    a.status = Status.PAID
    a.save()
    publish(u.id, "wallet.topped_up", {"top_up_id": str(a.id), "entry_id": str(a.entry_id), "amount": added,
                                       "currency": a.currency, "method": a.method, "method_name": name})


def out(a: PaymentAttempt) -> dict[str, Any]:
    going_back = a.status in (Status.SURPLUS, Status.RETURNED)
    return {"id": str(a.id), "method": a.method, "name": catalog.METHODS[a.method].name,
            "status": "returned" if going_back else a.status.lower(), "amount": a.amount - a.fee, "fee": a.fee,
            "total": a.amount, "currency": a.currency, "action": a.action if a.status == Status.WAITING else None,
            "reason": a.reason or None, "entry_id": str(a.entry_id) if a.entry_id else None,
            "created_at": a.created_at.isoformat()}
