from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, connection, transaction

from apps.accounts.models import User
from apps.core.errors import BilyonError, InsufficientFunds
from apps.ledger import services as ledger
from apps.ledger.models import AccountKind, JournalEntry, Posting


def _user(handle: str) -> uuid.UUID:
    return User.objects.create_user(handle=handle).id


def _fund(uid: uuid.UUID, ccy: str, amount: int) -> None:
    with transaction.atomic():
        ledger.transfer(source=ledger.system(AccountKind.FUNDING, ccy), destination=ledger.wallet(uid, ccy),
                        amount=amount, kind="DEPOSIT")


def test_validate_legs_rejects_unbalanced_and_zero() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(BilyonError, match="Unbalanced"):
        ledger.validate_legs([ledger.Leg(a, -100, "USD"), ledger.Leg(b, 99, "USD")])
    with pytest.raises(BilyonError, match="Zero"):
        ledger.validate_legs([ledger.Leg(a, 0, "USD"), ledger.Leg(b, 0, "USD")])
    with pytest.raises(BilyonError, match="at least two"):
        ledger.validate_legs([ledger.Leg(a, 0, "USD")])
    with pytest.raises(BilyonError, match="Unbalanced"):  # must balance per currency
        ledger.validate_legs([ledger.Leg(a, -100, "USD"), ledger.Leg(b, 100, "EUR")])
    ledger.validate_legs([ledger.Leg(a, -100, "USD"), ledger.Leg(b, 100, "USD"),
                          ledger.Leg(a, 92, "EUR"), ledger.Leg(b, -92, "EUR")])


def test_post_entry_requires_a_transaction() -> None:
    a, b = _user("ledger_tx_a"), _user("ledger_tx_b")
    with pytest.raises(RuntimeError, match="atomic"):
        ledger.transfer(source=ledger.wallet(a, "USD"), destination=ledger.wallet(b, "USD"), amount=1, kind="P2P")


def test_transfer_moves_balances_and_is_idempotent() -> None:
    a, b = _user("ledger_a"), _user("ledger_b")
    _fund(a, "USD", 10_000)
    with transaction.atomic():
        wa, wb = ledger.wallet(a, "USD"), ledger.wallet(b, "USD")
        e1, created1 = ledger.transfer(source=wa, destination=wb, amount=2_500, kind="P2P", idempotency_key="t-1")
        e2, created2 = ledger.transfer(source=wa, destination=wb, amount=2_500, kind="P2P", idempotency_key="t-1")
    assert created1 and not created2 and e1.id == e2.id
    assert (ledger.balance_of(a, "USD"), ledger.balance_of(b, "USD")) == (7_500, 2_500)


def test_insufficient_funds_rolls_back() -> None:
    a, b = _user("poor_a"), _user("poor_b")
    _fund(a, "USD", 100)
    with pytest.raises(InsufficientFunds):
        with transaction.atomic():
            ledger.transfer(source=ledger.wallet(a, "USD"), destination=ledger.wallet(b, "USD"), amount=101,
                            kind="P2P")
    assert ledger.balance_of(a, "USD") == 100


def test_database_trigger_rejects_unbalanced_entry() -> None:
    """Even code that bypasses the service layer cannot commit an unbalanced entry."""
    a = _user("trig_a")
    w = ledger.wallet(a, "USD")
    with pytest.raises(DatabaseError, match="unbalanced"):
        with transaction.atomic():
            e = JournalEntry.objects.create(kind="EVIL")
            Posting.objects.create(entry=e, account=w, amount=500, currency="USD")
    assert not JournalEntry.objects.filter(kind="EVIL").exists()


def test_postings_are_append_only() -> None:
    a = _user("imm_a")
    _fund(a, "USD", 1_000)
    with pytest.raises(DatabaseError, match="append-only"):
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute("UPDATE postings SET amount = amount * 2")


def test_concurrent_transfers_never_overdraw() -> None:
    a, b = _user("race_a"), _user("race_b")
    _fund(a, "USD", 1_000)
    ledger.wallet(b, "USD")

    def attempt(i: int) -> bool:
        try:
            with transaction.atomic():
                ledger.transfer(source=ledger.wallet(a, "USD"), destination=ledger.wallet(b, "USD"), amount=300,
                                kind="P2P", idempotency_key=f"race-{i}")
            return True
        except InsufficientFunds:
            return False
        finally:
            connection.close()  # each worker thread owns its own DB connection

    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(attempt, range(10)))
    assert sum(results) == 3  # 3 * 300 <= 1000 < 4 * 300
    assert ledger.balance_of(a, "USD") == 100
    assert ledger.balance_of(b, "USD") == 900
    with connection.cursor() as cur:
        cur.execute("SELECT COALESCE(SUM(amount), 0) FROM postings")
        assert cur.fetchone()[0] == 0  # global double-entry invariant
