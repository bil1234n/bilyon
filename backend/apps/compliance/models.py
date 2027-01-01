"""Compliance and operations: KYC submissions, fraud cases, maker-checker balance adjustments and an
append-only staff audit log."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from apps.core.crypto import keys, vault


class KycSubmission(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        REJECTED = "REJECTED"

    class IdType(models.TextChoices):
        FAYDA = "fayda"  # Ethiopian national digital ID (FIN)
        KEBELE = "kebele"
        PASSPORT = "passport"
        DRIVING = "driving"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="kyc_submissions")
    level = models.PositiveSmallIntegerField()  # level requested (1 or 2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    full_name = models.CharField(max_length=120)
    date_of_birth = models.DateField()
    id_type = models.CharField(max_length=10, choices=IdType.choices)
    # Sealed (core/crypto/vault.py): a database dump holds no ID numbers or photos. `id_hash` is a keyed hash that
    # only tells us when two accounts use the same document.
    id_number = models.CharField(max_length=200)
    id_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    address = models.CharField(max_length=200, blank=True, default="")
    document_image = models.BinaryField(null=True, blank=True)  # level 2: sealed photo of the ID (<= 2 MB)
    document_type = models.CharField(max_length=20, blank=True, default="")
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "kyc_submissions"

    def __str__(self) -> str:
        return f"KYC L{self.level} {self.user_id} {self.status}"

    @property
    def _context(self) -> str:
        return f"kyc:{self.id}"

    def set_document(self, id_number: str, image: bytes | None) -> None:
        self.id_number = vault.seal_text(id_number, self._context)
        self.id_hash = keys.mac("kyc-id", f"{self.id_type}|{id_number}".encode()).hex()
        self.document_image = vault.seal(image, self._context) if image else None

    @property
    def id_number_plain(self) -> str:
        return vault.open_text(self.id_number, self._context)

    @property
    def document_plain(self) -> bytes | None:
        if not self.document_image:
            return None
        blob = bytes(self.document_image)
        return vault.open_(blob, self._context) if blob[:1] == vault.VERSION else blob


class BusinessCheck(models.Model):
    """A shop asking for the green tick: its trade licence and tax number, looked at by a person."""

    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        REJECTED = "REJECTED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey("merchants.Merchant", on_delete=models.CASCADE, related_name="checks")
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    legal_name = models.CharField(max_length=120)
    tax_id = models.CharField(max_length=10, db_index=True)
    licence_number = models.CharField(max_length=60)
    licence_image = models.BinaryField()  # sealed (core/crypto/vault.py)
    licence_type = models.CharField(max_length=20)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "business_checks"
        constraints = [models.UniqueConstraint(fields=["merchant"], condition=models.Q(status="PENDING"),
                                               name="uq_business_check_pending")]

    def __str__(self) -> str:
        return f"check {self.legal_name} {self.status}"

    def seal_licence(self, image: bytes) -> None:
        self.licence_image = vault.seal(image, f"licence:{self.id}")

    @property
    def licence_plain(self) -> bytes:
        return vault.open_(bytes(self.licence_image), f"licence:{self.id}")


class RiskCase(models.Model):
    class Status(models.TextChoices):
        OPEN = "OPEN"
        CLOSED = "CLOSED"

    class Decision(models.TextChoices):
        FLAG = "FLAG"  # payment allowed, needs a look
        BLOCK = "BLOCK"  # payment refused

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="risk_cases")
    rule = models.CharField(max_length=40)
    decision = models.CharField(max_length=6, choices=Decision.choices)
    score = models.PositiveSmallIntegerField()
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    detail = models.JSONField(default=dict)
    status = models.CharField(max_length=6, choices=Status.choices, default=Status.OPEN)
    resolution = models.CharField(max_length=200, blank=True, default="")
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "risk_cases"

    def __str__(self) -> str:
        return f"{self.rule} {self.decision} {self.user_id}"

    @property
    def title(self) -> str:
        return {"velocity": "Many payments at once", "new_payee": "Large first payment to somebody new",
                "after_lockout": "Large payment soon after wrong PINs", "shared_id": "Same ID as another account",
                "shared_tax_id": "Same tax number as another business",
                "offline_double_spend": "Same offline money spent twice", "offline_nonce_replay": "Copied an offline payment",
                "offline_cap_exceeded": "Spent more offline than was loaded"
                }.get(self.rule, self.rule.replace("_", " ").capitalize())

    @property
    def why(self) -> str:
        d = self.detail or {}
        if "payments_10min" in d:
            return f"{d['payments_10min']} payments in the 10 minutes before"
        if self.rule == "new_payee":
            return "They had never paid this person before"
        if self.rule.startswith("offline_"):
            return "Their phone's offline money is frozen. The first payment was honoured, the second wasn't"
        if self.rule == "after_lockout":
            return "The PIN was locked within the last hour"
        return ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in d.items() if v not in (None, ""))[:120]


class Adjustment(models.Model):
    """A manual balance correction. One staff member requests it, a *different* one approves it."""

    class Status(models.TextChoices):
        PENDING = "PENDING"
        APPROVED = "APPROVED"
        REJECTED = "REJECTED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="adjustments")
    currency = models.CharField(max_length=3)
    amount = models.BigIntegerField()  # + credits the user's wallet, - debits it
    reason = models.CharField(max_length=200)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "adjustments"
        constraints = [models.CheckConstraint(condition=~models.Q(amount=0), name="ck_adjustment_nonzero")]

    def __str__(self) -> str:
        return f"{self.amount} {self.currency} for {self.user_id} ({self.status})"


class AuditLog(models.Model):
    """Every staff action. Append-only: a database trigger rejects UPDATE and DELETE."""

    id = models.BigAutoField(primary_key=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=40)
    target_type = models.CharField(max_length=20)
    target_id = models.CharField(max_length=64)
    detail = models.JSONField(default=dict)
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "audit_log"

    def __str__(self) -> str:
        return f"{self.actor_id} {self.action} {self.target_type}:{self.target_id}"
