from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class MiniApp(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="mini_apps")
    name = models.CharField(max_length=80)
    public_key = models.BinaryField()  # the app backend's P-256 key; intents must carry its ES256 signature
    scopes = models.JSONField(default=list)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "mini_apps"

    def __str__(self) -> str:
        return self.name


class MiniAppIntent(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        EXPIRED = "EXPIRED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    app = models.ForeignKey(MiniApp, on_delete=models.PROTECT, related_name="intents")
    external_ref = models.CharField(max_length=64)
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    memo = models.CharField(max_length=140, blank=True, default="")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    payer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                              related_name="+")
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "mini_app_intents"
        constraints = [models.UniqueConstraint(fields=["app", "external_ref"], name="uq_miniapp_intent_ref")]

    def __str__(self) -> str:
        return f"{self.external_ref} {self.amount} {self.currency} [{self.status}]"
