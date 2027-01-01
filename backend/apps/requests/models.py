from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class PaymentRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        PAID = "PAID"
        DECLINED = "DECLINED"
        CANCELLED = "CANCELLED"
        EXPIRED = "EXPIRED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="requests_sent")
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="requests_received")
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    memo = models.CharField(max_length=140, blank=True, default="")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    expires_at = models.DateTimeField()
    paid_entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")
    #: Set when this is somebody's share of a split bill.
    bill = models.ForeignKey("split.SplitBill", on_delete=models.PROTECT, null=True, blank=True, related_name="shares")
    responded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "payment_requests"
        indexes = [models.Index(fields=["payer", "status"]), models.Index(fields=["requester", "status"])]

    def __str__(self) -> str:
        return f"request {self.amount} {self.currency} [{self.status}]"
