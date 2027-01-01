"""Sending from your own wallet to a bank account, telebirr or M-PESA.

The bank tells us whose account it is, the sender agrees to that name, and we send to exactly that. The money leaves the
wallet first and is committed; only then is it handed to the bank, under a reference that makes handing it over twice
harmless. It waits in PAYOUT_TRANSIT until the bank says it arrived, or it goes back to the wallet with its fee.
"""
from __future__ import annotations

import secrets
import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.core.errors import BilyonError, Conflict, NotFound
from apps.core.throttle import hit
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import AccountKind
from apps.ledger.services import Leg
from apps.settlements import rails, services
from apps.settlements.models import BankTransfer

Status = BankTransfer.Status
MINIMUM = 1_000


def fee() -> int:
    return int(settings.BILYON["BANK_TRANSFER_FEE_MINOR"])


def look_up(user: User, bank: str, account: str) -> dict[str, Any]:
    hit(f"bank-name:{user.id}", 40, 3600, "That's a lot of accounts. Try again in an hour.")  # names aren't a phone book
    found = services.resolve(bank, account)
    return {**found, "bank_name": services.bank(bank).name, "fee": fee()}


def create(user: User, *, bank: str, account: str, name: str, amount: int, note: str, key: str) -> BankTransfer:
    if amount < MINIMUM:
        raise BilyonError("Send 10 birr or more", code="AMOUNT_TOO_SMALL")
    b = services.bank(bank)
    now = look_up(user, bank, account)
    if now["account_name"] != name:
        raise Conflict(f"This account belongs to {now['account_name']}. Check it again.", code="NAME_CHANGED",
                       detail={"account_name": now["account_name"]})
    f, number = fee(), "BT-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    with transaction.atomic():
        legs = [Leg(ledger.wallet(user.id, "ETB").id, -(amount + f), "ETB"),
                Leg(ledger.system(AccountKind.PAYOUT_TRANSIT, "ETB").id, amount, "ETB")]
        if f:
            legs.append(Leg(ledger.system(AccountKind.FEE_REVENUE, "ETB").id, f, "ETB"))
        entry, created = ledger.post_entry(
            kind="BANK_TRANSFER", legs=legs, idempotency_key=f"bank_transfer:{user.id}:{key}", limit_payer=user.id,
            description=f"{b.name} {now['account_number'][-4:]}", metadata={
                "to": name, "bank": b.code, "bank_name": b.name, "account": now["account_number"][-4:], "number": number,
                "fee": f, "note": note})
        if not created:
            return BankTransfer.objects.get(entry=entry)
        return BankTransfer.objects.create(
            number=number, user=user, bank=b.code, account_number=now["account_number"], account_name=name, amount=amount,
            fee=f, note=note, entry=entry)


def _claimed(pk: Any, status: str) -> BankTransfer | None:
    return BankTransfer.objects.select_for_update(skip_locked=True).filter(id=pk, status=status).first()


def hand_over(pk: Any) -> None:
    """Give a committed transfer to the bank. Safe to call again: the bank knows the number."""
    with transaction.atomic():
        t = _claimed(pk, Status.QUEUED)
        if t is None:
            return
        try:
            services.rail().send(services.bank(t.bank), t.account_number, t.account_name, t.amount, t.currency, t.number)
        except rails.RailDeclined as exc:
            _came_back(t, exc.message)
            return
        t.status = Status.SENT
        t.save(update_fields=["status", "updated_at"])


def _came_back(t: BankTransfer, why: str) -> None:
    legs = [Leg(ledger.system(AccountKind.PAYOUT_TRANSIT, t.currency).id, -t.amount, t.currency),
            Leg(ledger.wallet(t.user_id, t.currency).id, t.amount + t.fee, t.currency)]
    if t.fee:
        legs.append(Leg(ledger.system(AccountKind.FEE_REVENUE, t.currency).id, -t.fee, t.currency))
    bank = services.bank(t.bank).name
    ledger.post_entry(kind="BANK_TRANSFER_RETURNED", legs=legs, idempotency_key=f"bank_transfer_end:{t.id}",
                      description=f"{bank} sent it back", metadata={"to": t.account_name, "bank": t.bank, "bank_name": bank,
                                                                   "account": t.account_number[-4:], "number": t.number,
                                                                   "reason": why})
    _finish(t, Status.RETURNED, why)
    publish(t.user_id, "bank_transfer.returned", {
        "transfer_id": str(t.id), "entry_id": str(t.entry_id), "amount": t.amount, "currency": t.currency, "bank": bank,
        "name": t.account_name, "reason": why})


def _finish(t: BankTransfer, status: str, why: str = "") -> None:
    t.status, t.reason, t.finished_at = status, why[:200], timezone.now()
    t.save(update_fields=["status", "reason", "finished_at", "updated_at"])


def ask(pk: Any) -> None:
    """Has the bank finished with it?"""
    with transaction.atomic():
        t = _claimed(pk, Status.SENT)
        if t is None:
            return
        try:
            st = services.rail().status(t.number)
        except Exception:  # noqa: BLE001 - a broken connection must not stop the sweep
            st = {"state": "in_transit"}
        t.checks += 1
        t.save(update_fields=["checks", "updated_at"])
        if st["state"] == "paid":
            ledger.transfer(source=ledger.system(AccountKind.PAYOUT_TRANSIT, t.currency),
                            destination=ledger.system(AccountKind.FUNDING, t.currency), amount=t.amount,
                            kind="BANK_TRANSFER_PAID", idempotency_key=f"bank_transfer_end:{t.id}",
                            metadata={"number": t.number})
            _finish(t, Status.PAID)
            publish(t.user_id, "bank_transfer.paid", {
                "transfer_id": str(t.id), "entry_id": str(t.entry_id), "amount": t.amount, "currency": t.currency,
                "bank": services.bank(t.bank).name, "name": t.account_name})
        elif st["state"] == "returned":
            _came_back(t, str(st.get("reason") or "The bank sent it back"))


def sweep(min_age_seconds: int = 15) -> dict[str, int]:
    old = timezone.now() - timedelta(seconds=min_age_seconds)
    late = BankTransfer.objects.filter(updated_at__lte=old).order_by("updated_at")
    queued = list(late.filter(status=Status.QUEUED).values_list("id", flat=True)[:200])
    sent = list(late.filter(status=Status.SENT).values_list("id", flat=True)[:300])
    for pk in queued:
        hand_over(pk)
    for pk in sent:
        ask(pk)
    return {"handed over": len(queued), "asked about": len(sent)}


def get(user: User, pk: uuid.UUID) -> BankTransfer:
    t = BankTransfer.objects.filter(id=pk, user=user).first()
    if t is None:
        raise NotFound("Transfer not found", code="BANK_TRANSFER_NOT_FOUND")
    return t


def overview(user: User) -> dict[str, Any]:
    items = list(BankTransfer.objects.filter(user=user)[:40])
    people: dict[tuple[str, str], dict[str, str]] = {}
    for t in items:
        if t.status != Status.RETURNED:
            people.setdefault((t.bank, t.account_number), {
                "bank": t.bank, "bank_name": services.bank(t.bank).name, "account_number": t.account_number,
                "account_name": t.account_name})
    return {"banks": services.banks(), "fee": fee(), "minimum": MINIMUM, "recent": list(people.values())[:6],
            "items": [out(t) for t in items[:20]]}


def out(t: BankTransfer) -> dict[str, Any]:
    return {"id": str(t.id), "number": t.number, "bank": t.bank, "bank_name": services.bank(t.bank).name,
            "account_last4": t.account_number[-4:], "account_name": t.account_name, "amount": t.amount, "fee": t.fee,
            "currency": t.currency, "note": t.note,
            "status": {"PAID": "paid", "RETURNED": "returned"}.get(t.status, "on_the_way"), "reason": t.reason or None,
            "entry_id": str(t.entry_id), "created_at": t.created_at.isoformat(),
            "finished_at": t.finished_at.isoformat() if t.finished_at else None}
