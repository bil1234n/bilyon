from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class FxQuote(models.Model):
    class Status(models.TextChoices):
        LOCKED = "LOCKED"
        CONSUMED = "CONSUMED"
        EXPIRED = "EXPIRED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="fx_quotes")
    sell_currency = models.CharField(max_length=3)
    buy_currency = models.CharField(max_length=3)
    sell_amount = models.BigIntegerField()
    buy_amount = models.BigIntegerField()
    fee_amount = models.BigIntegerField()
    mid_rate = models.DecimalField(max_digits=28, decimal_places=12)
    fee_bps = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.LOCKED)
    expires_at = models.DateTimeField()
    consumed_entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
                                       related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "fx_quotes"
        indexes = [models.Index(fields=["status", "expires_at"])]

    def __str__(self) -> str:
        return f"{self.sell_amount} {self.sell_currency} -> {self.buy_amount} {self.buy_currency} ({self.status})"
