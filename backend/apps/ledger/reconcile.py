"""Ledger integrity checks (run from the ops console or `manage.py bilyon_reconcile` in cron; non-zero exit = page
someone). All checks are recomputed from postings, the immutable source of truth:

1. every journal entry balances to zero per currency
2. every account's stored balance equals the sum of its postings
3. trial balance: all balances in a currency sum to zero
4. no account below zero unless it is allowed to be
5. sub-ledgers tie out: DISPUTE_HOLD = held amounts of open disputes; AUTH_HOLD = payments authorised but not charged;
   PAYOUT_TRANSIT = payouts still on their way; pending bills are covered by BILLER_SETTLEMENT
"""

from __future__ import annotations

from typing import Any

from django.db import connection
from django.db.models import Sum
from django.utils import timezone

from apps.ledger.models import Account, AccountKind

LABELS = {
    AccountKind.USER_WALLET: "Customer wallets",
    AccountKind.MERCHANT_BALANCE: "Merchant balances",
    AccountKind.OFFLINE_RESERVE: "Offline reserves",
    AccountKind.LINK_ESCROW: "Payment link escrow",
    AccountKind.DISPUTE_HOLD: "Dispute holds",
    AccountKind.PAYOUT_TRANSIT: "Payouts in transit to banks",
    AccountKind.AGENT_FLOAT: "Agent float",
    AccountKind.AGENT_COMMISSIONS: "Agent commissions (expense)",
    AccountKind.WITHDRAWAL_HOLD: "Cash-out codes outstanding",
    AccountKind.AUTH_HOLD: "Held for businesses to charge later",
    AccountKind.BILLER_SETTLEMENT: "Owed to billers",
    AccountKind.FEE_REVENUE: "Fee revenue",
    AccountKind.FX_POOL: "FX pool",
    AccountKind.ADJUSTMENTS: "Adjustments & losses",
    AccountKind.FUNDING: "External funding (rails)",
}


def _major(minor: int) -> str:
    return f"{minor / 100:,.2f}"


def _rows(sql: str, params: list[Any] | None = None) -> list[tuple[Any, ...]]:
    with connection.cursor() as c:
        c.execute(sql, params or [])
        return list(c.fetchall())


def run() -> dict[str, Any]:
    from apps.bills.models import BillPayment
    from apps.disputes.models import Dispute

    unbalanced = _rows(
        "SELECT entry_id::text, currency, SUM(amount) FROM postings GROUP BY entry_id, currency "
        "HAVING SUM(amount) <> 0 LIMIT 50"
    )
    drift = _rows(
        "SELECT a.id::text, a.kind, a.currency, a.balance, COALESCE(SUM(p.amount), 0) AS computed "
        "FROM accounts a LEFT JOIN postings p ON p.account_id = a.id "
        "GROUP BY a.id HAVING a.balance <> COALESCE(SUM(p.amount), 0) LIMIT 50"
    )
    negative = list(
        Account.objects.filter(balance__lt=0, allow_negative=False).values_list("id", "kind", "currency", "balance")[
            :50
        ]
    )
    by_kind: dict[str, dict[str, int]] = {}
    for kind, ccy, total in (
        Account.objects.values_list("kind", "currency").annotate(t=Sum("balance")).order_by("currency", "kind")
    ):
        by_kind.setdefault(ccy, {})[kind] = total
    trial = {ccy: sum(k.values()) for ccy, k in by_kind.items()}

    held_open = sum(
        Dispute.objects.filter(status__in=Dispute.OPEN).values_list("held_amount", flat=True)
    )  # single-currency platform today; per-currency when disputes span currencies
    hold_balance = sum(v.get(AccountKind.DISPUTE_HOLD, 0) for v in by_kind.values())
    from apps.merchants.models import Payment
    from apps.settlements.models import BankPayout, BankTransfer, BulkItem

    transit = sum(v.get(AccountKind.PAYOUT_TRANSIT, 0) for v in by_kind.values())
    in_flight = sum(p.amount - p.fee for p in BankPayout.objects.filter(status="IN_TRANSIT").only("amount", "fee"))
    in_flight += BulkItem.objects.filter(status__in=BulkItem.ON_THE_WAY).aggregate(n=Sum("amount"))["n"] or 0
    in_flight += BankTransfer.objects.filter(status__in=BankTransfer.ON_THE_WAY).aggregate(n=Sum("amount"))["n"] or 0
    auth_hold = sum(v.get(AccountKind.AUTH_HOLD, 0) for v in by_kind.values())
    authorised = (Payment.objects.filter(status=Payment.Status.AUTHORIZED, livemode=True)
                  .aggregate(n=Sum("amount"))["n"] or 0)
    from apps.agents.models import Withdrawal

    wh = sum(v.get(AccountKind.WITHDRAWAL_HOLD, 0) for v in by_kind.values())
    vouchers = sum(w.amount + w.fee for w in Withdrawal.objects.filter(status="ACTIVE").only("amount", "fee"))
    pending_bills = BillPayment.objects.filter(status=BillPayment.Status.PENDING).aggregate(n=Sum("amount"))["n"] or 0
    biller_owed = sum(v.get(AccountKind.BILLER_SETTLEMENT, 0) for v in by_kind.values())

    checks = [
        {
            "name": "Every entry balances",
            "ok": not unbalanced,
            "detail": f"{len(unbalanced)} unbalanced" if unbalanced else "All entries sum to zero",
        },
        {
            "name": "Balances match their history",
            "ok": not drift,
            "detail": f"{len(drift)} accounts drifted" if drift else "Every account added up again",
        },
        {
            "name": "Everything together is zero",
            "ok": all(v == 0 for v in trial.values()),
            "detail": ", ".join(f"{c} {_major(v)}" for c, v in trial.items()) or "No accounts",
        },
        {
            "name": "Nobody is below zero",
            "ok": not negative,
            "detail": f"{len(negative)} accounts below zero" if negative else "None",
        },
        {
            "name": "Money held for disputes adds up",
            "ok": hold_balance == held_open,
            "detail": f"{_major(hold_balance)} held, {_major(held_open)} in open disputes",
        },
        {
            "name": "Money on its way to banks adds up",
            "ok": transit == in_flight,
            "detail": f"{_major(transit)} waiting, {_major(in_flight)} in transfers on their way",
        },
        {
            "name": "Money set aside for shops adds up",
            "ok": auth_hold == authorised,
            "detail": f"{_major(auth_hold)} set aside, {_major(authorised)} in payments to charge later",
        },
        {
            "name": "Money set aside for cash codes adds up",
            "ok": wh == vouchers,
            "detail": f"{_major(wh)} set aside, {_major(vouchers)} in open codes",
        },
        {
            "name": "Unconfirmed bills are covered",
            "ok": biller_owed >= pending_bills,
            "detail": f"{_major(biller_owed)} owed to billers, {_major(pending_bills)} not yet confirmed",
        },
    ]
    return {
        "ok": all(c["ok"] for c in checks),
        "checked_at": timezone.now(),
        "checks": checks,
        "unbalanced": unbalanced,
        "drift": drift,
        "negative": negative,
        "by_kind": {ccy: [(LABELS.get(k, k), k, v) for k, v in kinds.items()] for ccy, kinds in by_kind.items()},
        "trial": trial,
    }
