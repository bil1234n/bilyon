from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class Agent(models.Model):
    """A shop that turns cash into e-money and back (telebirr / M-PESA agent). Its float is an AGENT_FLOAT account."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE"
        SUSPENDED = "SUSPENDED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="agent")
    code = models.CharField(max_length=7, unique=True)  # 7 digits: never confused with a 6-digit merchant till
    name = models.CharField(max_length=80)
    location = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "agents"

    def __str__(self) -> str:
        return f"{self.name} ({self.code})"


class Withdrawal(models.Model):
    """A customer's cash-out voucher: money held until an agent redeems the one-time code, or it expires."""

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE"
        REDEEMED = "REDEEMED"
        EXPIRED = "EXPIRED"
        CANCELLED = "CANCELLED"  # by the customer, or locked after too many wrong codes

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="withdrawals")
    amount = models.BigIntegerField()  # cash the customer receives
    fee = models.BigIntegerField()
    currency = models.CharField(max_length=3, default="ETB")
    code_hash = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField()
    agent = models.ForeignKey(Agent, on_delete=models.PROTECT, null=True, blank=True, related_name="withdrawals")
    hold_entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    close_entry = models.ForeignKey(
        "ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "agent_withdrawals"
        indexes = [models.Index(fields=["status", "expires_at"]), models.Index(fields=["customer", "-created_at"])]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0) & Q(fee__gte=0), name="ck_withdrawal_amounts")]

    def __str__(self) -> str:
        return f"{self.customer_id} {self.amount} {self.status}"


class AgentTransaction(models.Model):
    """The agent's own log (cash in, cash out, float top-ups) with the commission earned on each."""

    class Kind(models.TextChoices):
        CASH_IN = "CASH_IN"
        CASH_OUT = "CASH_OUT"
        FLOAT_TOPUP = "FLOAT_TOPUP"

    id = models.BigAutoField(primary_key=True)
    agent = models.ForeignKey(Agent, on_delete=models.PROTECT, related_name="transactions")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+")
    amount = models.BigIntegerField()
    commission = models.BigIntegerField(default=0)
    currency = models.CharField(max_length=3, default="ETB")
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "agent_transactions"
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.kind} {self.amount}"
