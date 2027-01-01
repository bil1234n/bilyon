"""Merchant payouts to bank accounts and mobile wallets (Chapa / Stripe-style settlements).

Money:  create   MERCHANT_BALANCE -amount  ->  PAYOUT_TRANSIT +(amount - fee), FEE_REVENUE +fee
        paid     PAYOUT_TRANSIT -net       ->  FUNDING +net                (the money has left the platform)
        returned PAYOUT_TRANSIT -net, FEE_REVENUE -fee -> MERCHANT_BALANCE +amount (everything restored)
The rail is called inside the creating transaction (bounded timeout): a definite decline rolls everything back.
"""

from __future__ import annotations

import re
import secrets
from datetime import date, timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.phone import notify_sms
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountKind
from apps.ledger.services import Leg
from apps.merchants import webhooks
from apps.merchants.models import Merchant
from apps.risk.services import cooling_off_until
from apps.settlements import rails
from apps.settlements.models import BankAccount, BankPayout, PayoutSchedule  # noqa: F401 (PayoutSchedule re-exported)

Status = BankPayout.Status
_rail: rails.Rail | None = None


def rail() -> rails.Rail:
    global _rail
    if _rail is None:
        _rail = rails.from_settings()
    return _rail


def set_rail(r: rails.Rail | None) -> None:
    global _rail
    _rail = r


def fee() -> int:
    return int(settings.BILYON.get("PAYOUT_FEE_MINOR", 500))


def bank(code: str) -> rails.Bank:
    b = rails.BANKS.get((code or "").lower())
    if b is None:
        raise NotFound("Choose a bank", code="BANK_NOT_FOUND")
    return b


def _account_no(b: rails.Bank, raw: str) -> str:
    acct = re.sub(r"[\s-]", "", raw or "")
    if not re.fullmatch(b.pattern, acct):
        raise BilyonError(f"Check the {b.label.lower()} for {b.name}", code="BANK_ACCOUNT_INVALID")
    return acct


def banks() -> list[dict[str, str]]:
    return [{"code": b.code, "name": b.name, "kind": b.kind, "label": b.label} for b in rails.BANKS.values()]


def resolve(code: str, account: str) -> dict[str, str]:
    b = bank(code)
    acct = _account_no(b, account)
    return {"bank": b.code, "account_number": acct, "account_name": rail().resolve(b, acct)}


def accounts(m: Merchant) -> list[BankAccount]:
    return list(m.bank_accounts.filter(removed_at__isnull=True).order_by("-is_default", "created_at"))


def add_account(m: Merchant, actor: User, code: str, account: str) -> BankAccount:
    info = resolve(code, account)  # the holder's name always comes from the bank, never from the form
    with transaction.atomic():
        if m.bank_accounts.filter(
            removed_at__isnull=True, bank=info["bank"], account_number=info["account_number"]
        ).exists():
            raise Conflict("That account is already saved", code="BANK_ACCOUNT_EXISTS")
        first = not m.bank_accounts.filter(removed_at__isnull=True).exists()
        ba = BankAccount.objects.create(
            merchant=m,
            bank=info["bank"],
            account_number=info["account_number"],
            account_name=info["account_name"],
            is_default=first,
            added_by=actor,
        )
    # security: the owner always hears about new payout destinations, whoever added them
    publish(
        m.owner_id,
        "security.event",
        {
            "kind": "PAYOUT_ACCOUNT_ADDED",
            "detail": f"{bank(ba.bank).name} ••{ba.account_number[-4:]} ({ba.account_name}) by {actor.display_name}",
        },
        notify=True,
    )
    notify_sms(m.owner, f"A new payout account was added to {m.name}: {bank(ba.bank).name} ending "
                        f"{ba.account_number[-4:]}. Not you? Remove it in the dashboard and change your PIN.")
    return ba


def usable_from(ba: BankAccount) -> Any:
    """Whoever gets into a dashboard adds their own bank account first. A day's wait, plus a message to the owner,
    is what stops that from emptying the balance."""
    return ba.created_at + timedelta(hours=settings.BILYON["PAYOUT_NEW_ACCOUNT_HOLD_HOURS"])


def set_default(m: Merchant, account_id: Any) -> BankAccount:
    with transaction.atomic():
        ba = m.bank_accounts.select_for_update().filter(id=account_id, removed_at__isnull=True).first()
        if ba is None:
            raise NotFound("Bank account not found", code="NOT_FOUND")
        m.bank_accounts.filter(is_default=True).exclude(id=ba.id).update(is_default=False)
        ba.is_default = True
        ba.save(update_fields=["is_default"])
    return ba


def remove_account(m: Merchant, account_id: Any) -> None:
    with transaction.atomic():
        ba = m.bank_accounts.select_for_update().filter(id=account_id, removed_at__isnull=True).first()
        if ba is None:
            raise NotFound("Bank account not found", code="NOT_FOUND")
        ba.removed_at, was_default, ba.is_default = timezone.now(), ba.is_default, False
        ba.save(update_fields=["removed_at", "is_default"])
        if was_default:
            nxt = m.bank_accounts.filter(removed_at__isnull=True).order_by("created_at").first()
            if nxt:
                nxt.is_default = True
                nxt.save(update_fields=["is_default"])


def _number() -> str:
    return "PO-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))


def _expected(now: Any, b: rails.Bank) -> Any:
    if b.kind == "wallet":
        return now + timedelta(minutes=10)
    d = now + timedelta(days=1)  # next business day for banks
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def create_payout(
    m: Merchant,
    amount: int,
    account_id: Any | None = None,
    actor: User | None = None,
    idem: str | None = None,
    automatic: bool = False,
    currency: str = "ETB",
) -> BankPayout:
    if m.status != Merchant.Status.ACTIVE:
        raise Conflict("Payouts are paused for this business", code="MERCHANT_SUSPENDED")
    if m.owner.frozen_at is not None:
        raise Forbidden("The owner's account is on hold, so payouts are paused", code="ACCOUNT_FROZEN")
    if (until := cooling_off_until(m.owner_id)) is not None:
        raise Forbidden("The owner's PIN was reset recently, so bank payouts are paused for a day",
                        code="COOLING_OFF", detail={"until": until.isoformat()})
    f = fee()
    minimum = int(settings.BILYON.get("PAYOUT_MIN_MINOR", 10_000))
    if amount < max(minimum, f + 1):
        raise BilyonError(
            f"The minimum bank payout is {max(minimum, f + 1) / 100:,.2f} {currency}",
            code="PAYOUT_TOO_SMALL",
            detail={"minimum": max(minimum, f + 1), "fee": f},
        )
    key = f"bank_payout:{m.id}:{idem}" if idem else None
    if key:
        prior = BankPayout.objects.filter(entry__idempotency_key=key).first()
        if prior:
            return prior
    with transaction.atomic():
        qs = m.bank_accounts.filter(removed_at__isnull=True)
        ba = (qs.filter(id=account_id) if account_id else qs.filter(is_default=True)).first()
        if ba is None:
            raise NotFound(
                "Add a bank account first" if not account_id else "Bank account not found", code="BANK_ACCOUNT_REQUIRED"
            )
        if usable_from(ba) > timezone.now():
            raise Conflict("New bank accounts can be used after a day, in case it wasn't you who added it",
                           code="PAYOUT_ACCOUNT_ON_HOLD", detail={"from": usable_from(ba).isoformat()})
        b = bank(ba.bank)
        bal = ledger.get_or_create_account(m.owner_id, AccountKind.MERCHANT_BALANCE, currency)
        number = _number()
        entry, created = ledger.post_entry(
            kind="BANK_PAYOUT",
            idempotency_key=key or f"bank_payout:{number}",
            description=f"Payout {number} to {b.name} ••{ba.account_number[-4:]}",
            metadata={
                "merchant": {"name": m.name, "short_code": m.short_code},
                "payout": number,
                "bank": b.code,
                "account": ba.account_number[-4:],
            },
            legs=[
                Leg(bal.id, -amount, currency),
                Leg(ledger.system(AccountKind.PAYOUT_TRANSIT, currency).id, amount - f, currency),
                Leg(ledger.system(AccountKind.FEE_REVENUE, currency).id, f, currency),
            ],
        )
        if not created:
            return BankPayout.objects.get(entry=entry)
        now = timezone.now()
        p = BankPayout.objects.create(
            number=number,
            merchant=m,
            bank_account=ba,
            bank=ba.bank,
            account_number=ba.account_number,
            account_name=ba.account_name,
            amount=amount,
            fee=f,
            currency=currency,
            automatic=automatic,
            initiated_by=actor,
            entry=entry,
            expected_at=_expected(now, b),
        )
        rail().send(b, ba.account_number, ba.account_name, p.net, currency, number)  # RailDeclined -> rollback
        webhooks.emit(m, "payout.created", out(p))
    return p


def _settle(p: BankPayout, st: dict[str, Any]) -> None:
    transit = ledger.system(AccountKind.PAYOUT_TRANSIT, p.currency)
    if st["state"] == "paid":
        p.settle_entry, _ = ledger.transfer(
            source=transit,
            destination=ledger.system(AccountKind.FUNDING, p.currency),
            amount=p.net,
            kind="BANK_PAYOUT_SETTLED",
            idempotency_key=f"bank_payout_settle:{p.id}",
            metadata={"payout": p.number},
        )
        p.status = Status.PAID
        event = "payout.paid"
    else:
        bal = ledger.get_or_create_account(p.merchant.owner_id, AccountKind.MERCHANT_BALANCE, p.currency)
        legs = [Leg(transit.id, -p.net, p.currency), Leg(bal.id, p.amount, p.currency)]
        if p.fee:
            legs.append(Leg(ledger.system(AccountKind.FEE_REVENUE, p.currency).id, -p.fee, p.currency))
        p.settle_entry, _ = ledger.post_entry(
            kind="BANK_PAYOUT_RETURNED",
            legs=legs,
            idempotency_key=f"bank_payout_settle:{p.id}",
            description=f"Payout {p.number} returned",
            metadata={"payout": p.number, "reason": st.get("reason", "")},
        )
        p.status = Status.RETURNED
        p.failure_reason = str(st.get("reason") or "Returned by the bank")[:200]
        event = "payout.failed"
    p.resolved_at = timezone.now()
    p.save()
    webhooks.emit(p.merchant, event, out(p))
    if event == "payout.failed":
        publish(
            p.merchant.owner_id,
            "payout.returned",
            {"number": p.number, "amount": p.amount, "currency": p.currency, "reason": p.failure_reason},
            notify=True,
        )


def poll_in_transit(min_age_seconds: int = 60, limit: int = 200) -> dict[str, int]:
    counts = {"paid": 0, "returned": 0, "in_transit": 0}
    cutoff = timezone.now() - timedelta(seconds=min_age_seconds)
    for pid in (
        BankPayout.objects.filter(status=Status.IN_TRANSIT, created_at__lte=cutoff)
        .order_by("created_at")
        .values_list("id", flat=True)[:limit]
    ):
        with transaction.atomic():
            p = (
                BankPayout.objects.select_for_update(skip_locked=True, of=("self",))
                .select_related("merchant")
                .filter(id=pid, status=Status.IN_TRANSIT)
                .first()
            )
            if p is None:
                continue
            try:
                st = rail().status(p.number)
            except Exception:  # noqa: BLE001 - a broken rail must not stop the sweep
                st = {"state": "in_transit"}
            p.status_checks += 1
            if st["state"] in ("paid", "returned"):
                _settle(p, st)
                counts[st["state"]] += 1
            else:
                p.save(update_fields=["status_checks"])
                counts["in_transit"] += 1
    return counts


def schedule_of(m: Merchant) -> PayoutSchedule:
    return PayoutSchedule.objects.get_or_create(merchant=m)[0]


def set_schedule(m: Merchant, interval: str, weekday: int = 0, minimum: int = 100_000) -> PayoutSchedule:
    s = schedule_of(m)
    if interval.upper() not in PayoutSchedule.Interval.values:
        raise BilyonError("Choose how often to pay out", code="SCHEDULE_INVALID")
    if interval.upper() != "MANUAL" and not m.bank_accounts.filter(removed_at__isnull=True, is_default=True).exists():
        raise BilyonError("Add a bank account before turning on automatic payouts", code="BANK_ACCOUNT_REQUIRED")
    s.interval, s.weekday, s.minimum_amount = interval.upper(), max(0, min(6, int(weekday))), max(fee() + 1, minimum)
    s.save()
    return s


def run_scheduled(today: date | None = None) -> int:
    """Pay out the whole available ETB balance for every schedule that is due today (once per day)."""
    today = today or timezone.localdate()
    n = 0
    due = PayoutSchedule.objects.exclude(interval="MANUAL").exclude(last_run_on=today).select_related("merchant")
    for s in due:
        if s.interval == "WEEKLY" and today.weekday() != s.weekday:
            continue
        m = s.merchant
        bal = (
            Account.objects.filter(owner_id=m.owner_id, kind=AccountKind.MERCHANT_BALANCE, currency="ETB")
            .values_list("balance", flat=True)
            .first()
            or 0
        )
        s.last_run_on = today
        s.save(update_fields=["last_run_on"])
        if bal >= s.minimum_amount and m.status == Merchant.Status.ACTIVE:
            try:
                create_payout(m, bal, idem=f"auto:{today.isoformat()}", automatic=True)
                n += 1
            except BilyonError:
                continue  # e.g. no default account / rail declined: tried again on the next due day
    return n


def out(p: BankPayout) -> dict[str, Any]:
    b = rails.BANKS.get(p.bank)
    return {
        "id": str(p.id),
        "number": p.number,
        "status": p.status.lower(),
        "amount": p.amount,
        "fee": p.fee,
        "net": p.net,
        "currency": p.currency,
        "automatic": p.automatic,
        "destination": {
            "bank": p.bank,
            "bank_name": b.name if b else p.bank,
            "account_last4": p.account_number[-4:],
            "account_name": p.account_name,
        },
        "failure_reason": p.failure_reason or None,
        "expected_at": p.expected_at.isoformat(),
        "created_at": p.created_at.isoformat(),
        "resolved_at": p.resolved_at.isoformat() if p.resolved_at else None,
    }


def account_out(a: BankAccount) -> dict[str, Any]:
    b = rails.BANKS.get(a.bank)
    return {
        "id": str(a.id),
        "bank": a.bank,
        "bank_name": b.name if b else a.bank,
        "kind": b.kind if b else "bank",
        "account_number_masked": "•" * max(0, len(a.account_number) - 4) + a.account_number[-4:],
        "account_name": a.account_name,
        "is_default": a.is_default,
        "created_at": a.created_at.isoformat(),
    }
