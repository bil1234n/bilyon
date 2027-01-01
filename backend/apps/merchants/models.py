"""Merchant platform: businesses, API keys, payments (checkout / QR / push-to-pay / buy goods), refunds and
signed webhooks."""
from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.crypto import vault


class Merchant(models.Model):
    class Category(models.TextChoices):
        RETAIL = "retail"
        FOOD = "food"
        TRANSPORT = "transport"
        UTILITIES = "utilities"
        SERVICES = "services"
        ONLINE = "online"
        OTHER = "other"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE"
        SUSPENDED = "SUSPENDED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="merchant")
    name = models.CharField(max_length=80)
    short_code = models.CharField(max_length=6, unique=True)  # telebirr-style "Buy goods" till number
    category = models.CharField(max_length=16, choices=Category.choices, default=Category.OTHER)
    fee_bps = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    # Set by our staff after checking the trade licence. Until then payers see "not verified".
    verified_at = models.DateTimeField(null=True, blank=True)
    tax_id = models.CharField(max_length=10, blank=True, default="")  # copied from the approved business check
    # Public profile shown on checkout pages, receipts and invoices
    support_phone = models.CharField(max_length=16, blank=True, default="")
    support_email = models.CharField(max_length=120, blank=True, default="")
    website = models.URLField(max_length=200, blank=True, default="")
    statement_descriptor = models.CharField(max_length=22, blank=True, default="")
    brand_color = models.CharField(max_length=7, blank=True, default="#0C3A2B")
    methods_off = models.JSONField(default=list, blank=True)  # ways to pay this business doesn't want (telebirr, card...)
    allowed_origins = models.JSONField(default=list, blank=True)  # websites that may show our checkout inside their page
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "merchants"
        constraints = [models.CheckConstraint(condition=Q(short_code__regex=r"^[0-9]{6}$"),
                                              name="ck_merchants_short_code")]

    def __str__(self) -> str:
        return f"{self.name} ({self.short_code})"


class ApiKey(models.Model):
    class Kind(models.TextChoices):
        SECRET = "secret"
        PUBLISHABLE = "publishable"  # no longer made: it never opened anything

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="api_keys")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    livemode = models.BooleanField(default=True)  # bsk_live_… moves real money; bsk_test_… never does
    prefix = models.CharField(max_length=20)  # shown in the dashboard, e.g. "bsk_live_3f9a"
    key_hash = models.CharField(max_length=64, unique=True)
    last4 = models.CharField(max_length=4)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "merchant_api_keys"

    def __str__(self) -> str:
        return f"{self.prefix}…{self.last4}"


class Payment(models.Model):
    """One customer payment to a merchant. `tx_ref` is the merchant's own unique reference (Chapa-style);
    `ref_id` is Bilyon's short receipt number shown to both sides."""

    class Status(models.TextChoices):
        PENDING = "PENDING"
        AUTHORIZED = "AUTHORIZED"  # the customer agreed and the money is set aside; the business charges it later
        SUCCEEDED = "SUCCEEDED"
        FAILED = "FAILED"        # customer declined the push prompt
        CANCELLED = "CANCELLED"  # merchant cancelled before payment, or let an authorised payment go
        EXPIRED = "EXPIRED"

    class Capture(models.TextChoices):
        AUTOMATIC = "automatic"  # paying charges the customer
        MANUAL = "manual"        # paying sets the money aside; the business charges all or part of it within a week

    class Channel(models.TextChoices):
        CHECKOUT = "CHECKOUT"    # hosted page / deep link / dynamic QR
        PUSH = "PUSH"            # merchant pushed a prompt to the customer's phone
        BUY_GOODS = "BUY_GOODS"  # customer paid the short code from the app
        LINK = "LINK"            # reusable payment link
        INVOICE = "INVOICE"
        SUBSCRIPTION = "SUBSCRIPTION"  # charged under a PIN-approved mandate
        TOUCH = "TOUCH"          # two phones held together, with or without internet
        GUEST = "GUEST"          # customer paid on the seller's phone (face/fingerprint check + guest PIN)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.PROTECT, related_name="payments")
    livemode = models.BooleanField(default=True)
    tx_ref = models.CharField(max_length=64)
    ref_id = models.CharField(max_length=12, unique=True)
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    fee = models.BigIntegerField(default=0)
    amount_refunded = models.BigIntegerField(default=0)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    channel = models.CharField(max_length=12, choices=Channel.choices, default=Channel.CHECKOUT)
    method = models.CharField(max_length=12, default="bilyon")  # where the money came from: bilyon, telebirr, mpesa, card
    payer_label = models.CharField(max_length=60, blank=True, default="")  # "0911...67" or "Visa ending 4242"
    capture = models.CharField(max_length=10, choices=Capture.choices, default=Capture.AUTOMATIC)
    authorized_amount = models.BigIntegerField(null=True, blank=True)  # what was set aside; `amount` is what was charged
    capture_before = models.DateTimeField(null=True, blank=True)
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="merchant_payments")
    customer_phone = models.CharField(max_length=16, blank=True, default="")
    customer_email = models.CharField(max_length=120, blank=True, default="")
    customer_name = models.CharField(max_length=120, blank=True, default="")
    title = models.CharField(max_length=80, blank=True, default="")
    description = models.CharField(max_length=240, blank=True, default="")
    callback_url = models.URLField(max_length=500, blank=True, default="")
    return_url = models.URLField(max_length=500, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
                              related_name="+")
    push_count = models.PositiveSmallIntegerField(default=0)
    failure_reason = models.CharField(max_length=40, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField()
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "merchant_payments"
        constraints = [
            models.UniqueConstraint(fields=["merchant", "livemode", "tx_ref"], name="uq_payment_merchant_mode_txref"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_payment_amount_positive"),
            models.CheckConstraint(condition=Q(amount_refunded__gte=0) & Q(amount_refunded__lte=models.F("amount")),
                                   name="ck_payment_refund_bounds"),
        ]
        indexes = [models.Index(fields=["merchant", "livemode", "-created_at"]),
                   models.Index(fields=["status", "expires_at"])]

    def __str__(self) -> str:
        return f"{self.ref_id} {self.amount} {self.currency} {self.status}"


class Partner(models.Model):
    """Another Bilyon business that gets a share of this one's sales: a seller on a marketplace, a courier, a landlord.
    It has to accept first, because refunds take its share back."""

    class Status(models.TextChoices):
        INVITED = "INVITED"
        ACTIVE = "ACTIVE"
        ENDED = "ENDED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="partners")
    business = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="partner_of")
    percent_bps = models.PositiveIntegerField(null=True, blank=True)
    flat_amount = models.BigIntegerField(null=True, blank=True)  # per sale, minor units
    every_sale = models.BooleanField(default=False)  # otherwise only payments that name this partner
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.INVITED)
    created_at = models.DateTimeField(auto_now_add=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "merchant_partners"
        constraints = [
            models.UniqueConstraint(fields=["merchant", "business"], condition=~Q(status="ENDED"),
                                    name="uq_partner_active"),
            models.CheckConstraint(condition=~Q(merchant=models.F("business")), name="ck_partner_not_self"),
            models.CheckConstraint(condition=Q(percent_bps__isnull=False, flat_amount__isnull=True, percent_bps__gt=0,
                                               percent_bps__lte=10000)
                                   | Q(percent_bps__isnull=True, flat_amount__isnull=False, flat_amount__gt=0),
                                   name="ck_partner_share"),
        ]

    def __str__(self) -> str:
        return f"{self.business_id} shares {self.merchant_id}"


class PaymentShare(models.Model):
    """What one partner gets of one payment. The rule is fixed when the payment is created, the amount when it's paid."""

    id = models.BigAutoField(primary_key=True)
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="shares")
    partner = models.ForeignKey(Partner, on_delete=models.PROTECT, related_name="shares")
    percent_bps = models.PositiveIntegerField(null=True, blank=True)
    flat_amount = models.BigIntegerField(null=True, blank=True)
    amount = models.BigIntegerField(default=0)    # paid to the partner
    returned = models.BigIntegerField(default=0)  # taken back by refunds

    class Meta:
        db_table = "merchant_payment_shares"
        constraints = [
            models.UniqueConstraint(fields=["payment", "partner"], name="uq_share_payment_partner"),
            models.CheckConstraint(condition=Q(amount__gte=0, returned__gte=0) & Q(returned__lte=models.F("amount")),
                                   name="ck_share_bounds"),
        ]

    def __str__(self) -> str:
        return f"{self.amount} of {self.payment_id} to {self.partner_id}"


class Refund(models.Model):
    class Status(models.TextChoices):
        SUCCEEDED = "SUCCEEDED"
        PENDING = "PENDING"  # telebirr, M-PESA or the card bank hasn't confirmed yet
        FAILED = "FAILED"    # they refused it; the money is back in the business balance

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="refunds")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUCCEEDED)
    provider_ref = models.CharField(max_length=64, blank=True, default="")
    failure_reason = models.CharField(max_length=140, blank=True, default="")
    amount = models.BigIntegerField()
    reason = models.CharField(max_length=140, blank=True, default="")
    entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
                              related_name="+")  # null for test-mode refunds
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "merchant_refunds"
        constraints = [models.CheckConstraint(condition=Q(amount__gt=0), name="ck_refund_amount_positive")]

    def __str__(self) -> str:
        return f"refund {self.amount} of {self.payment_id}"


class WebhookEndpoint(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="webhooks")
    livemode = models.BooleanField(default=True)
    url = models.URLField(max_length=500)
    secret = models.CharField(max_length=200)  # signing secret (whsec_…), sealed; read `signing_secret`
    events = models.JSONField(default=list, blank=True)  # empty = every event
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "merchant_webhooks"

    def __str__(self) -> str:
        return self.url

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self.secret.startswith("s1."):
            self.secret = vault.seal_text(self.secret, f"webhook:{self.id}")
        super().save(*args, **kwargs)

    @property
    def signing_secret(self) -> str:
        return vault.open_text(self.secret, f"webhook:{self.id}")


class WebhookEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="events")
    livemode = models.BooleanField(default=True)
    type = models.CharField(max_length=40)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "merchant_events"
        indexes = [models.Index(fields=["merchant", "-created_at"])]

    def __str__(self) -> str:
        return f"{self.type} {self.id}"


class WebhookDelivery(models.Model):
    class Kind(models.TextChoices):
        WEBHOOK = "WEBHOOK"    # signed POST of the event to a registered endpoint
        CALLBACK = "CALLBACK"  # GET to the payment's callback_url with ?trx_ref&ref_id&status

    class Status(models.TextChoices):
        PENDING = "PENDING"
        SUCCEEDED = "SUCCEEDED"
        FAILED = "FAILED"

    id = models.BigAutoField(primary_key=True)
    event = models.ForeignKey(WebhookEvent, on_delete=models.CASCADE, related_name="deliveries")
    endpoint = models.ForeignKey(WebhookEndpoint, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="deliveries")
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.WEBHOOK)
    url = models.URLField(max_length=500)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    last_error = models.CharField(max_length=200, blank=True, default="")
    last_duration_ms = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "merchant_webhook_deliveries"
        indexes = [models.Index(fields=["status", "next_attempt_at"])]

    def __str__(self) -> str:
        return f"{self.kind} {self.status} -> {self.url}"


class ApiRequestLog(models.Model):
    """Every merchant API call (Stripe's request log): what was called, with which key mode, and how it ended."""

    id = models.BigAutoField(primary_key=True)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="request_logs")
    livemode = models.BooleanField(default=True)
    method = models.CharField(max_length=8)
    path = models.CharField(max_length=200)
    status = models.PositiveSmallIntegerField()
    duration_ms = models.PositiveIntegerField()
    request_id = models.CharField(max_length=64, blank=True, default="")
    idempotency_key = models.CharField(max_length=128, blank=True, default="")
    error_code = models.CharField(max_length=40, blank=True, default="")
    source = models.CharField(max_length=12, default="api")  # api | dashboard | app
    ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "merchant_api_logs"
        indexes = [models.Index(fields=["merchant", "livemode", "-created_at"])]

    def __str__(self) -> str:
        return f"{self.method} {self.path} {self.status}"


class MerchantMember(models.Model):
    """A teammate with dashboard access to a business (the owner is implicit and always has every permission)."""

    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Administrator"
        DEVELOPER = "DEVELOPER", "Developer"
        SUPPORT = "SUPPORT", "Support"
        CASHIER = "CASHIER", "Cashier"
        VIEWER = "VIEWER", "View only"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=12, choices=Role.choices)
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "merchant_members"
        constraints = [models.UniqueConstraint(fields=["merchant", "user"], name="uq_merchant_member")]

    def __str__(self) -> str:
        return f"{self.user_id} {self.role} @ {self.merchant_id}"


class TeamActivity(models.Model):
    """What each teammate did in the dashboard (refunds, keys, payouts, team changes...)."""

    id = models.BigAutoField(primary_key=True)
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="activity")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    action = models.CharField(max_length=40)
    summary = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "merchant_team_activity"
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.action}: {self.summary}"
