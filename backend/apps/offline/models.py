from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class Device(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE"
        FROZEN = "FROZEN"   # caught double-spending: no new allowances
        REVOKED = "REVOKED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="devices")
    name = models.CharField(max_length=80)
    kid = models.CharField(max_length=32, unique=True)
    public_key = models.BinaryField()  # 65-byte uncompressed P-256 point from the Secure Enclave / Keystore
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "devices"

    def __str__(self) -> str:
        return f"{self.name} ({self.kid})"


class OfflineAllowance(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE"
        RELEASED = "RELEASED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    device = models.ForeignKey(Device, on_delete=models.PROTECT, related_name="allowances")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="allowances")
    currency = models.CharField(max_length=3)
    cap_amount = models.BigIntegerField()
    spent_amount = models.BigIntegerField(default=0)
    max_seq_seen = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    reserve_entry = models.OneToOneField("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")
    release_entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
                                      related_name="+")

    class Meta:
        db_table = "offline_allowances"
        constraints = [models.CheckConstraint(condition=Q(spent_amount__lte=F("cap_amount")), name="ck_allowance_cap")]
        indexes = [models.Index(fields=["status", "expires_at"])]

    def __str__(self) -> str:
        return f"allowance {self.cap_amount} {self.currency} [{self.status}]"


class OfflineToken(models.Model):
    """A settled offline payment. UNIQUE(allowance, seq) and UNIQUE(nonce) make double-spends impossible to commit."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    allowance = models.ForeignKey(OfflineAllowance, on_delete=models.PROTECT, related_name="tokens")
    seq = models.PositiveIntegerField()
    nonce = models.BinaryField(max_length=16, unique=True)
    payee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    # Set when the payee was a business till; `payee` is then its owner.
    merchant_payment = models.ForeignKey("merchants.Payment", on_delete=models.PROTECT, null=True, blank=True,
                                         related_name="+")
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    token_hash = models.CharField(max_length=64, unique=True)
    raw = models.BinaryField()
    issued_at = models.DateTimeField()
    synced_at = models.DateTimeField(auto_now_add=True)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    entry = models.OneToOneField("ledger.JournalEntry", on_delete=models.PROTECT, related_name="+")

    class Meta:
        db_table = "offline_tokens"
        constraints = [models.UniqueConstraint(fields=["allowance", "seq"], name="uq_offline_tokens_allowance_seq")]

    def __str__(self) -> str:
        return f"token seq {self.seq} ({self.amount} {self.currency})"


class OfflineAuditLog(models.Model):
    id = models.BigAutoField(primary_key=True)
    allowance = models.ForeignKey(OfflineAllowance, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    device = models.ForeignKey(Device, on_delete=models.PROTECT, null=True, blank=True, related_name="audit")
    event = models.CharField(max_length=32, db_index=True)
    token_hash = models.CharField(max_length=64)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "offline_audit_log"

    def __str__(self) -> str:
        return f"{self.event} {self.created_at:%Y-%m-%d %H:%M}"
