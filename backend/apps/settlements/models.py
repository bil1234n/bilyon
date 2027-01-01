from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class BankAccount(models.Model):
    """A merchant's verified payout destination (bank account or mobile wallet)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey("merchants.Merchant", on_delete=models.CASCADE, related_name="bank_accounts")
    bank = models.CharField(max_length=16)
    account_number = models.CharField(max_length=24)
    account_name = models.CharField(max_length=120)  # as returned by the bank's name lookup
    is_default = models.BooleanField(default=False)
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "merchant_bank_accounts"
        constraints = [
            models.UniqueConstraint(
                fields=["merchant", "bank", "account_number"],
                condition=Q(removed_at__isnull=True),
                name="uq_active_bank_account",
            ),
            models.UniqueConstraint(
                fields=["merchant"],
                condition=Q(is_default=True, removed_at__isnull=True),
                name="uq_one_default_bank_account",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.bank} ••{self.account_number[-4:]}"


class BankPayout(models.Model):
    class Status(models.TextChoices):
        IN_TRANSIT = "IN_TRANSIT"  # debited from the balance, sent to the bank rail
        PAID = "PAID"  # the bank confirmed the credit
        RETURNED = "RETURNED"  # the bank sent it back (closed account...): balance and fee restored

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number = models.CharField(max_length=16, unique=True)  # PO-XXXXXXXX, shown on bank statements
    merchant = models.ForeignKey("merchants.Merchant", on_delete=models.PROTECT, related_name="bank_payouts")
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name="payouts")
    bank = models.CharField(max_length=16)  # snapshot: the account row can be removed later
    account_number = models.CharField(max_length=24)
    account_name = models.CharField(max_length=120)
    amount = models.BigIntegerField()  # leaves the balance
    fee = models.BigIntegerField(default=0)  # kept by Bilyon; the bank receives amount - fee
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.IN_TRANSIT)
    automatic = models.BooleanField(default=False)
    failure_reason = models.CharField(max_length=200, blank=True, default="")
    initiated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    settle_entry = models.ForeignKey(
        "ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    status_checks = models.PositiveIntegerField(default=0)
    expected_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "merchant_bank_payouts"
        indexes = [models.Index(fields=["merchant", "-created_at"]), models.Index(fields=["status", "created_at"])]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0) & Q(fee__gte=0), name="ck_payout_amounts")]

    def __str__(self) -> str:
        return f"{self.number} {self.status}"

    @property
    def net(self) -> int:
        return self.amount - self.fee


class PayoutSchedule(models.Model):
    class Interval(models.TextChoices):
        MANUAL = "MANUAL", "Manual"
        DAILY = "DAILY", "Every day"
        WEEKLY = "WEEKLY", "Every week"

    merchant = models.OneToOneField(
        "merchants.Merchant", on_delete=models.CASCADE, primary_key=True, related_name="payout_schedule"
    )
    interval = models.CharField(max_length=8, choices=Interval.choices, default=Interval.MANUAL)
    weekday = models.PositiveSmallIntegerField(default=0)  # 0 = Monday (weekly)
    minimum_amount = models.BigIntegerField(default=100_000)  # don't pay out tiny balances (minor units)
    last_run_on = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "merchant_payout_schedules"

    def __str__(self) -> str:
        return f"{self.merchant_id} {self.interval}"


class BulkPayout(models.Model):
    """Paying many people at once: salaries, suppliers, prize money. Prepared on the web or by the API, approved by the
    owner on their own phone."""

    class Status(models.TextChoices):
        CHECKING = "CHECKING"    # looking every name up
        READY = "READY"          # waiting for the owner
        SENDING = "SENDING"
        DONE = "DONE"
        CANCELLED = "CANCELLED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey("merchants.Merchant", on_delete=models.PROTECT, related_name="bulk_payouts")
    title = models.CharField(max_length=80)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CHECKING)
    currency = models.CharField(max_length=3, default="ETB")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    source = models.CharField(max_length=10, default="dashboard")  # or "api"
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "merchant_bulk_payouts"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["merchant", "-created_at"]), models.Index(fields=["status"])]

    def __str__(self) -> str:
        return f"{self.title} {self.status}"


class BulkItem(models.Model):
    class Status(models.TextChoices):
        CHECKING = "CHECKING"
        READY = "READY"
        PROBLEM = "PROBLEM"  # can't be paid as it is: see `reason`
        QUEUED = "QUEUED"    # approved, not sent yet
        SENT = "SENT"        # on its way at the bank
        PAID = "PAID"
        FAILED = "FAILED"    # the money is back in the business balance

    class Match(models.TextChoices):
        SAME = "same"
        CLOSE = "close"
        DIFFERENT = "different"
        UNKNOWN = ""

    ON_THE_WAY = ("QUEUED", "SENT")

    id = models.BigAutoField(primary_key=True)
    batch = models.ForeignKey(BulkPayout, on_delete=models.CASCADE, related_name="items")
    position = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    bank = models.CharField(max_length=16, default="bilyon")  # "bilyon" pays a wallet by phone number
    account = models.CharField(max_length=24)
    amount = models.BigIntegerField()
    fee = models.BigIntegerField(default=0)
    note = models.CharField(max_length=80, blank=True, default="")
    number = models.CharField(max_length=16, unique=True)  # the bank's reference
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.CHECKING)
    match = models.CharField(max_length=10, choices=Match.choices, blank=True, default="")
    found = models.CharField(max_length=60, blank=True, default="")  # who the account belongs to, initials only
    reason = models.CharField(max_length=200, blank=True, default="")
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                  related_name="+")
    checks = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "merchant_bulk_items"
        ordering = ["position"]
        indexes = [models.Index(fields=["status"])]
        constraints = [
            models.UniqueConstraint(fields=["batch", "position"], name="uq_bulk_position"),
            models.CheckConstraint(condition=Q(amount__gt=0) & Q(fee__gte=0), name="ck_bulk_amounts"),
        ]

    def __str__(self) -> str:
        return f"{self.number} {self.amount} {self.status}"


class BankTransfer(models.Model):
    """Somebody sends money from their own wallet to a bank account, telebirr or M-PESA."""

    class Status(models.TextChoices):
        QUEUED = "QUEUED"      # left the wallet, not handed to the bank yet
        SENT = "SENT"          # the bank has it
        PAID = "PAID"          # it arrived
        RETURNED = "RETURNED"  # it came back: amount and fee are in the wallet again

    ON_THE_WAY = ("QUEUED", "SENT")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number = models.CharField(max_length=16, unique=True)  # BT-XXXXXXXX: the bank's reference, and the receipt's
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bank_transfers")
    bank = models.CharField(max_length=16)
    account_number = models.CharField(max_length=24)
    account_name = models.CharField(max_length=120)  # what the bank said, and what the sender agreed to
    amount = models.BigIntegerField()  # what arrives
    fee = models.BigIntegerField(default=0)
    currency = models.CharField(max_length=3, default="ETB")
    note = models.CharField(max_length=80, blank=True, default="")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED)
    reason = models.CharField(max_length=200, blank=True, default="")
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    checks = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "bank_transfers"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "-created_at"]), models.Index(fields=["status", "updated_at"])]
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0) & Q(fee__gte=0), name="ck_bank_transfer_amounts")]

    def __str__(self) -> str:
        return f"{self.number} {self.status}"
