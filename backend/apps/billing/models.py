"""Payment links (Stripe Payment Links), invoices (PayPal / Stripe Invoicing) and subscriptions with PIN-approved
mandates (Stripe Billing, telebirr-style recurring approval)."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.merchants.models import Merchant, Payment


class PaymentLink(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="links")
    livemode = models.BooleanField(default=True)
    slug = models.CharField(max_length=12, unique=True)
    title = models.CharField(max_length=80)
    description = models.CharField(max_length=240, blank=True, default="")
    amount = models.BigIntegerField(null=True, blank=True)  # null = customer chooses
    min_amount = models.BigIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3)
    active = models.BooleanField(default=True)
    max_payments = models.PositiveIntegerField(null=True, blank=True)  # e.g. 50 tickets
    payments_count = models.PositiveIntegerField(default=0)
    total_collected = models.BigIntegerField(default=0)
    success_message = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "billing_links"
        constraints = [
            models.CheckConstraint(condition=Q(amount__isnull=True) | Q(amount__gt=0), name="ck_link_amount_positive")
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.slug})"


class Invoice(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        OPEN = "OPEN"
        PAID = "PAID"
        VOID = "VOID"
        UNCOLLECTIBLE = "UNCOLLECTIBLE"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="invoices")
    livemode = models.BooleanField(default=True)
    number = models.CharField(max_length=24)
    status = models.CharField(max_length=14, choices=Status.choices, default=Status.DRAFT)
    customer_name = models.CharField(max_length=120)
    customer_phone = models.CharField(max_length=16, blank=True, default="")
    customer_email = models.CharField(max_length=120, blank=True, default="")
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="invoices"
    )
    currency = models.CharField(max_length=3)
    items = models.JSONField(default=list)  # [{"description", "quantity", "unit_amount", "amount"}]
    subtotal = models.BigIntegerField(default=0)
    tax_bps = models.PositiveIntegerField(default=0)  # e.g. 1500 = 15% VAT
    tax = models.BigIntegerField(default=0)
    total = models.BigIntegerField(default=0)
    memo = models.CharField(max_length=500, blank=True, default="")
    due_date = models.DateField()
    payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    sent_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "billing_invoices"
        constraints = [models.UniqueConstraint(fields=["merchant", "livemode", "number"], name="uq_invoice_number")]
        indexes = [models.Index(fields=["merchant", "livemode", "-created_at"])]

    def __str__(self) -> str:
        return self.number


class Plan(models.Model):
    class Interval(models.TextChoices):
        DAY = "day"
        WEEK = "week"
        MONTH = "month"
        YEAR = "year"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="plans")
    livemode = models.BooleanField(default=True)
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=240, blank=True, default="")
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    interval = models.CharField(max_length=5, choices=Interval.choices, default=Interval.MONTH)
    interval_count = models.PositiveSmallIntegerField(default=1)
    trial_days = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "billing_plans"
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="ck_plan_amount_positive")]

    def __str__(self) -> str:
        return self.name


class Subscription(models.Model):
    class Status(models.TextChoices):
        TRIALING = "TRIALING"
        ACTIVE = "ACTIVE"
        PAST_DUE = "PAST_DUE"
        CANCELED = "CANCELED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="subscriptions")
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(max_length=10, choices=Status.choices)
    current_period_start = models.DateTimeField()
    current_period_end = models.DateTimeField()
    cancel_at_period_end = models.BooleanField(default=False)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    last_payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    mandate_approved_at = models.DateTimeField()  # when the customer approved recurring charges with their PIN
    canceled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=40, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "billing_subscriptions"
        constraints = [
            models.UniqueConstraint(
                fields=["plan", "customer"], condition=~Q(status="CANCELED"), name="uq_active_sub_per_plan"
            )
        ]
        indexes = [models.Index(fields=["status", "current_period_end"])]

    def __str__(self) -> str:
        return f"{self.customer_id} -> {self.plan_id} ({self.status})"
