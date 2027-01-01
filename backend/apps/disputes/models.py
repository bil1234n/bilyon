from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class Dispute(models.Model):
    class Reason(models.TextChoices):
        NOT_RECEIVED = "NOT_RECEIVED", "Didn't receive the product or service"
        NOT_AS_DESCRIBED = "NOT_AS_DESCRIBED", "Not as described or faulty"
        DUPLICATE = "DUPLICATE", "Charged more than once"
        UNAUTHORIZED = "UNAUTHORIZED", "I didn't make this payment"
        CANCELED = "CANCELED", "Cancelled, but still charged"
        OTHER = "OTHER", "Something else"

    class Status(models.TextChoices):
        NEEDS_RESPONSE = "NEEDS_RESPONSE"  # waiting for the merchant (deadline: respond_by)
        UNDER_REVIEW = "UNDER_REVIEW"  # merchant answered; Bilyon operations decide
        WON = "WON"  # merchant won: held funds released back to the merchant
        LOST = "LOST"  # customer won (decided, accepted by the merchant, or no response): customer refunded
        WITHDRAWN = "WITHDRAWN"  # customer withdrew: held funds released

    OPEN = (Status.NEEDS_RESPONSE, Status.UNDER_REVIEW)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number = models.CharField(max_length=16, unique=True)  # DP-XXXXXXXX, quoted to support
    payment = models.ForeignKey("merchants.Payment", on_delete=models.PROTECT, related_name="disputes")
    merchant = models.ForeignKey("merchants.Merchant", on_delete=models.PROTECT, related_name="disputes")
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="disputes")
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    held_amount = models.BigIntegerField(default=0)  # what could be held from the merchant balance when opened
    reason = models.CharField(max_length=20, choices=Reason.choices)
    customer_note = models.TextField(max_length=1000)
    merchant_response = models.TextField(max_length=2000, blank=True, default="")
    merchant_evidence = models.JSONField(default=dict, blank=True)  # tracking no., delivery date, receipt ref...
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.NEEDS_RESPONSE)
    respond_by = models.DateTimeField()
    responded_at = models.DateTimeField(null=True, blank=True)
    resolution_note = models.CharField(max_length=300, blank=True, default="")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    platform_loss = models.BigIntegerField(default=0)  # part of a customer refund the merchant couldn't cover
    hold_entry = models.ForeignKey(
        "ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    resolve_entry = models.ForeignKey(
        "ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "disputes"
        indexes = [
            models.Index(fields=["merchant", "status", "-created_at"]),
            models.Index(fields=["status", "respond_by"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["payment"],
                condition=Q(status__in=["NEEDS_RESPONSE", "UNDER_REVIEW"]),
                name="uq_one_open_dispute_per_payment",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_dispute_amount_positive"),
        ]

    def __str__(self) -> str:
        return f"{self.number} {self.status}"

    @property
    def is_open(self) -> bool:
        return self.status in self.OPEN
