"""One try at bringing money in from outside (telebirr, M-PESA, a card): to pay a checkout, or to fill your own wallet."""
from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class PaymentAttempt(models.Model):
    class Status(models.TextChoices):
        WAITING = "WAITING"    # the customer is paying at telebirr, M-PESA or their bank
        PAID = "PAID"
        FAILED = "FAILED"
        SURPLUS = "SURPLUS"    # money came in that we can't keep (paid twice, wrong amount): being sent back
        RETURNED = "RETURNED"  # ... and it's back with the customer

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment = models.ForeignKey("merchants.Payment", on_delete=models.PROTECT, null=True, blank=True, related_name="attempts")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                             related_name="top_ups")  # set instead of `payment` when somebody fills their own wallet
    method = models.CharField(max_length=12)
    connector = models.CharField(max_length=12)  # "sandbox" or "live"
    reference = models.CharField(max_length=24, unique=True)  # our order number at the provider, letters and digits only
    provider_ref = models.CharField(max_length=80, blank=True, default="")
    phone = models.CharField(max_length=16, blank=True, default="")
    amount = models.BigIntegerField()  # what the provider collects
    fee = models.BigIntegerField(default=0)  # for filling a wallet: part of `amount` (a business's fee is on its payment)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING)
    action = models.JSONField(default=dict)  # what the customer does next: {"type": "redirect", "url"} | {"type": "phone"}
    state = models.JSONField(default=dict)   # the connector's own notes (session ids)
    received = models.BigIntegerField(null=True, blank=True)  # what the provider says arrived
    reason = models.CharField(max_length=160, blank=True, default="")
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    checks = models.PositiveIntegerField(default=0)
    next_check_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "payment_attempts"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "next_check_at"])]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0) & Q(fee__gte=0), name="ck_attempt_amount"),
            models.CheckConstraint(condition=Q(payment__isnull=False, user__isnull=True)
                                   | Q(payment__isnull=True, user__isnull=False), name="ck_attempt_for_one_thing"),
            # one attempt can pay a payment, ever
            models.UniqueConstraint(fields=["payment"], condition=Q(status="PAID"), name="uq_attempt_paid_once"),
        ]

    def __str__(self) -> str:
        return f"{self.method} {self.reference} {self.status}"

    # what the provider shows the person paying
    @property
    def payee(self) -> str:
        return self.payment.merchant.name if self.payment else "Bilyon"

    @property
    def label(self) -> str:
        return f"{self.payment.title or 'Payment'} {self.payment.ref_id}" if self.payment else "Add money to your wallet"

    @property
    def shown_ref(self) -> str:
        return self.payment.ref_id if self.payment else self.reference[-10:]
