"""Double-entry ledger. All money is signed BIGINT minor units."""
from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class AccountKind(models.TextChoices):
    USER_WALLET = "USER_WALLET"
    OFFLINE_RESERVE = "OFFLINE_RESERVE"  # per user: funds escrowed behind an offline allowance
    LINK_ESCROW = "LINK_ESCROW"          # per user: funds behind active payment links
    ADJUSTMENTS = "ADJUSTMENTS"          # system: approved manual corrections (maker-checker)
    BILLER_SETTLEMENT = "BILLER_SETTLEMENT"  # system: money owed to utilities / telcos for bills and airtime
    AGENT_COMMISSIONS = "AGENT_COMMISSIONS"  # system expense: cash-in commissions paid to agents (goes negative)
    AGENT_FLOAT = "AGENT_FLOAT"          # per agent: e-money given out on cash-in / received on cash-out
    WITHDRAWAL_HOLD = "WITHDRAWAL_HOLD"  # system: customer cash-out vouchers not yet redeemed
    AUTH_HOLD = "AUTH_HOLD"              # system: customer money set aside for a business that charges later
    PAYOUT_TRANSIT = "PAYOUT_TRANSIT"    # system: payouts on their way (banks, and bulk payouts being sent)
    DISPUTE_HOLD = "DISPUTE_HOLD"        # system: merchant funds held while a customer dispute is open
    MERCHANT_BALANCE = "MERCHANT_BALANCE"  # per merchant owner: collected sales, net of fees, until paid out
    FX_POOL = "FX_POOL"                  # system: FX liquidity per currency (may go negative)
    FEE_REVENUE = "FEE_REVENUE"          # system
    FUNDING = "FUNDING"                  # system: external rails clearing (may go negative)


NEGATIVE_ALLOWED = {AccountKind.FX_POOL, AccountKind.FUNDING, AccountKind.ADJUSTMENTS, AccountKind.AGENT_COMMISSIONS}


class Account(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                              related_name="accounts")
    kind = models.CharField(max_length=24, choices=AccountKind.choices)
    currency = models.CharField(max_length=3)
    balance = models.BigIntegerField(default=0)
    allow_negative = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "accounts"
        constraints = [
            models.UniqueConstraint(fields=["owner", "kind", "currency"], name="uq_accounts_owner_kind_ccy",
                                    nulls_distinct=False),
            models.CheckConstraint(condition=Q(allow_negative=True) | Q(balance__gte=0),
                                   name="ck_accounts_non_negative"),
        ]

    def __str__(self) -> str:
        return f"{self.kind}:{self.currency}:{self.owner_id or 'system'}"


class JournalEntry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=32, db_index=True)
    idempotency_key = models.CharField(max_length=160, unique=True, null=True, blank=True)
    description = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "journal_entries"
        verbose_name_plural = "journal entries"

    def __str__(self) -> str:
        return f"{self.kind} {self.id}"


class Posting(models.Model):
    """Append-only: corrections are new reversing entries (enforced by a database trigger)."""

    id = models.BigAutoField(primary_key=True)
    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="postings")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="postings")
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)

    class Meta:
        db_table = "postings"
        constraints = [models.CheckConstraint(condition=~Q(amount=0), name="ck_postings_nonzero")]
        indexes = [models.Index(fields=["account", "-id"])]

    def __str__(self) -> str:
        return f"{self.amount:+d} {self.currency} on {self.account_id}"
