"""Double-entry ledger service.

Invariants
* Every journal entry has >= 2 postings and, per currency, the postings sum to zero (checked here and again
  by a DEFERRABLE constraint trigger at COMMIT; see migration 0002).
* Balances change in the same transaction as the postings. Touched accounts are row-locked in ascending id
  order (deadlock-free) and re-read under the lock, so concurrent transfers cannot overdraw.
* Accounts without `allow_negative` never go below zero (CHECK constraint + explicit check).
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from django.db import IntegrityError, transaction

from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, InsufficientFunds
from apps.ledger.models import NEGATIVE_ALLOWED, Account, AccountKind, JournalEntry, Posting


@dataclass(frozen=True)
class Leg:
    account_id: uuid.UUID
    amount: int
    currency: str


def get_or_create_account(owner_id: uuid.UUID | None, kind: str, currency: str) -> Account:
    currency = validate_currency(currency)
    try:
        with transaction.atomic():
            acct, _ = Account.objects.get_or_create(owner_id=owner_id, kind=kind, currency=currency,
                                                    defaults={"allow_negative": kind in NEGATIVE_ALLOWED})
            return acct
    except IntegrityError:  # concurrent creator won
        return Account.objects.get(owner_id=owner_id, kind=kind, currency=currency)


def wallet(user_id: uuid.UUID, currency: str) -> Account:
    return get_or_create_account(user_id, AccountKind.USER_WALLET, currency)


def system(kind: str, currency: str) -> Account:
    return get_or_create_account(None, kind, currency)


def validate_legs(legs: list[Leg]) -> None:
    if len(legs) < 2:
        raise BilyonError("A journal entry needs at least two postings", code="LEDGER_INVALID")
    sums: dict[str, int] = defaultdict(int)
    for leg in legs:
        if not isinstance(leg.amount, int) or isinstance(leg.amount, bool):
            raise BilyonError("Amounts must be integer minor units", code="LEDGER_INVALID")
        if leg.amount == 0:
            raise BilyonError("Zero-amount posting", code="LEDGER_INVALID")
        sums[leg.currency] += leg.amount
    unbalanced = {c: s for c, s in sums.items() if s != 0}
    if unbalanced:
        raise BilyonError(f"Unbalanced entry: {unbalanced}", code="LEDGER_UNBALANCED")


def post_entry(*, kind: str, legs: list[Leg], idempotency_key: str | None = None, description: str = "",
               metadata: dict[str, Any] | None = None, limit_payer: uuid.UUID | None = None
               ) -> tuple[JournalEntry, bool]:
    """Post a balanced entry. Must be called inside `transaction.atomic()`.

    `limit_payer`: enforce that user's spending limits (risk app) on what leaves their wallet, checked after
    the wallet is row-locked. Returns (entry, created); an existing `idempotency_key` moves nothing.
    Live `balance.updated` / `transaction.posted` events go to every affected user after COMMIT."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("post_entry must run inside transaction.atomic()")
    validate_legs(legs)
    if idempotency_key:
        existing = JournalEntry.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing, False

    ids = sorted({leg.account_id for leg in legs})
    accounts = {a.id: a for a in Account.objects.select_for_update().filter(id__in=ids).order_by("id")}
    if len(accounts) != len(ids):
        raise BilyonError("Unknown account in entry", code="LEDGER_INVALID")

    deltas: dict[uuid.UUID, int] = defaultdict(int)
    for leg in legs:
        if accounts[leg.account_id].currency != leg.currency:
            raise BilyonError("Posting currency does not match account", code="LEDGER_INVALID")
        deltas[leg.account_id] += leg.amount
    if limit_payer is not None:
        from apps.risk.services import check_outgoing

        # whoever gets the most: a sale can be shared with partners
        gets = [(deltas[i], a.owner_id) for i, a in accounts.items() if deltas[i] > 0 and a.owner_id
                and a.owner_id != limit_payer]
        payee = max(gets, key=lambda g: g[0])[1] if gets else None
        for acct_id, delta in deltas.items():
            a = accounts[acct_id]
            if a.owner_id == limit_payer and a.kind == AccountKind.USER_WALLET and delta < 0:
                check_outgoing(limit_payer, a.currency, -delta, payee, kind)
    for acct_id, delta in deltas.items():
        acct = accounts[acct_id]
        if acct.balance + delta < 0 and not acct.allow_negative:
            raise InsufficientFunds("Insufficient funds", detail={
                "account_kind": acct.kind, "currency": acct.currency, "available": acct.balance, "required": -delta})
        acct.balance += delta
    Account.objects.bulk_update(list(accounts.values()), ["balance"])

    entry = JournalEntry.objects.create(kind=kind, idempotency_key=idempotency_key, description=description,
                                        metadata=metadata or {})
    Posting.objects.bulk_create([
        Posting(entry=entry, account_id=leg.account_id, amount=leg.amount, currency=leg.currency) for leg in legs])
    _notify(entry, accounts, deltas)
    return entry, True


def _notify(entry: JournalEntry, accounts: dict[uuid.UUID, Account], deltas: dict[uuid.UUID, int]) -> None:
    from apps.events.publisher import publish

    for acct_id, delta in deltas.items():
        a = accounts[acct_id]
        if a.owner_id is None or delta == 0:
            continue
        publish(a.owner_id, "balance.updated", {"account_id": str(a.id), "kind": a.kind, "currency": a.currency,
                                                "balance": a.balance})
        publish(a.owner_id, "transaction.posted", {"entry_id": str(entry.id), "kind": entry.kind, "amount": delta,
                                                   "currency": a.currency, "account_kind": a.kind})


def transfer(*, source: Account, destination: Account, amount: int, kind: str, idempotency_key: str | None = None,
             description: str = "", metadata: dict[str, Any] | None = None, limit_payer: uuid.UUID | None = None
             ) -> tuple[JournalEntry, bool]:
    if amount <= 0:
        raise BilyonError("Amount must be positive", code="INVALID_AMOUNT")
    if source.currency != destination.currency:
        raise BilyonError("Cross-currency transfer requires an FX quote", code="CURRENCY_MISMATCH")
    if source.id == destination.id:
        raise BilyonError("Cannot transfer to the same account", code="SAME_ACCOUNT")
    return post_entry(kind=kind, idempotency_key=idempotency_key, description=description, metadata=metadata,
                      limit_payer=limit_payer, legs=[Leg(source.id, -amount, source.currency),
                            Leg(destination.id, amount, destination.currency)])


def balances(user_id: uuid.UUID) -> list[Account]:
    return list(Account.objects.filter(owner_id=user_id).order_by("kind", "currency"))


def balance_of(user_id: uuid.UUID, currency: str, kind: str = AccountKind.USER_WALLET) -> int:
    acct = Account.objects.filter(owner_id=user_id, kind=kind, currency=currency).first()
    return acct.balance if acct else 0
