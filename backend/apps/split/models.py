from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class SplitGroup(models.Model):
    class Status(models.TextChoices):
        OPEN = "OPEN"
        CLOSED = "CLOSED"
        CANCELLED = "CANCELLED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    geohash = models.CharField(max_length=12, db_index=True)
    anchor_ts_ms = models.BigIntegerField()
    closes_at_ms = models.BigIntegerField()
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                              related_name="+")
    total_amount = models.BigIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3, null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "split_groups"
        indexes = [models.Index(fields=["status", "closes_at_ms"])]

    def __str__(self) -> str:
        return f"split {self.geohash} [{self.status}]"


class SplitMember(models.Model):
    group = models.ForeignKey(SplitGroup, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    event_ts_ms = models.BigIntegerField()
    geohash = models.CharField(max_length=12)
    share_amount = models.BigIntegerField(null=True, blank=True)
    paid_entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")

    class Meta:
        db_table = "split_members"
        constraints = [models.UniqueConstraint(fields=["group", "user"], name="uq_split_member")]
        ordering = ["event_ts_ms"]

    def __str__(self) -> str:
        return f"{self.user_id} in {self.group_id}"


class SplitBill(models.Model):
    """A bill one person paid for the whole table. Everybody else gets a money request for their share."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="split_bills")
    total_amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    memo = models.CharField(max_length=140, blank=True, default="")
    reminded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "split_bills"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["owner", "-created_at"])]

    def __str__(self) -> str:
        return f"bill {self.total_amount} {self.currency}"
