from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class GuestPaySettings(models.Model):
    """One person's permission to pay with somebody else's phone. Off until they turn it on in their own app. The PIN
    here only works for this, so a stranger's phone never sees the one that opens the wallet."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True, related_name="guest_pay"
    )
    enabled = models.BooleanField(default=False)
    pin_hash = models.CharField(max_length=200)
    per_payment = models.BigIntegerField()  # home currency, minor units
    per_day = models.BigIntegerField()
    wrong_pins = models.PositiveSmallIntegerField(default=0)
    locked_at = models.DateTimeField(null=True, blank=True)
    # Face / fingerprint matching is done by the national ID service; we keep a keyed hash of its number for them.
    identity_provider = models.CharField(max_length=20, blank=True, default="")
    identity_subject = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "guest_pay_settings"

    def __str__(self) -> str:
        return f"guest pay {self.user_id} {'on' if self.enabled else 'off'}"


class GuestPayment(models.Model):
    """One attempt to pay on somebody else's phone. `user` stays empty when the number can't pay this way; the phone
    is never told, the owner of the number is."""

    class Status(models.TextChoices):
        STARTED = "STARTED"
        PAID = "PAID"
        FAILED = "FAILED"

    class Proof(models.TextChoices):
        NONE = "", "Not checked"
        SMS = "sms", "Code to their number"
        FACE = "face", "Face or fingerprint"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    initiator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    device = models.ForeignKey("accounts.TrustedDevice", on_delete=models.SET_NULL, null=True, related_name="+")
    merchant = models.ForeignKey("merchants.Merchant", on_delete=models.PROTECT, related_name="+")
    payment = models.OneToOneField(
        "merchants.Payment", on_delete=models.PROTECT, null=True, blank=True, related_name="guest_payment"
    )
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    title = models.CharField(max_length=80, blank=True, default="")
    phone = models.CharField(max_length=16)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    refusal = models.CharField(max_length=20, blank=True, default="")  # why `user` is empty; for the owner and support
    proof = models.CharField(max_length=8, choices=Proof.choices, blank=True, default=Proof.NONE)
    checked_at = models.DateTimeField(null=True, blank=True)
    code_mac = models.CharField(max_length=64, blank=True, default="")
    codes_sent = models.PositiveSmallIntegerField(default=0)
    tries = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.STARTED)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "guest_payments"
        indexes = [models.Index(fields=["user", "-created_at"]), models.Index(fields=["merchant", "-created_at"])]

    def __str__(self) -> str:
        return f"guest {self.amount} {self.currency} at {self.merchant_id} [{self.status}]"


class IdentityCheck(models.Model):
    """A round trip to the identity service: linking your face to your wallet, or proving it at a till."""

    class Purpose(models.TextChoices):
        LINK = "LINK"
        PAY = "PAY"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    purpose = models.CharField(max_length=4, choices=Purpose.choices)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, related_name="+")
    guest = models.ForeignKey(GuestPayment, on_delete=models.CASCADE, null=True, related_name="identity_checks")
    provider = models.CharField(max_length=20)
    nonce = models.CharField(max_length=64)
    verifier = models.CharField(max_length=64)  # PKCE
    done_at = models.DateTimeField(null=True, blank=True)
    matched = models.BooleanField(null=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "identity_checks"

    def __str__(self) -> str:
        return f"{self.purpose} {self.provider} {self.id}"
