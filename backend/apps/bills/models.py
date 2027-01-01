from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class BillPayment(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"  # provider outcome unknown (timeout / 5xx): money held, reconciled by the sweeper
        SUCCEEDED = "SUCCEEDED"
        FAILED = "FAILED"
        REFUNDED = "REFUNDED"  # provider confirmed failure after we had debited: money returned

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bill_payments")
    biller = models.CharField(max_length=32)
    account_number = models.CharField(max_length=40)
    account_name = models.CharField(max_length=120, blank=True, default="")
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3, default="ETB")
    status = models.CharField(max_length=10, choices=Status.choices)
    receipt_no = models.CharField(max_length=40, blank=True, default="")
    token = models.CharField(max_length=40, blank=True, default="")  # prepaid electricity token, voucher PIN
    units = models.CharField(max_length=40, blank=True, default="")  # e.g. "82.4 kWh", "Bundle 2 GB"
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    refund_entry = models.ForeignKey(
        "ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    failure_reason = models.CharField(max_length=200, blank=True, default="")
    status_checks = models.PositiveIntegerField(default=0)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "bill_payments"
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["status", "created_at"], name="bill_status_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.biller} {self.account_number} {self.amount}"


class SavedBiller(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_billers")
    biller = models.CharField(max_length=32)
    account_number = models.CharField(max_length=40)
    nickname = models.CharField(max_length=40, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "saved_billers"
        constraints = [models.UniqueConstraint(fields=["user", "biller", "account_number"], name="uq_saved_biller")]

    def __str__(self) -> str:
        return f"{self.nickname or self.account_number} ({self.biller})"
