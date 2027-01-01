"""Merchant platform HTTP API.

Three audiences:
* **Merchant servers** authenticate with a secret API key (`Authorization: Bearer bsk_…`). The same endpoints
  also accept the business owner's app session, so the mobile Business screen uses them too.
* **Customers** (app session): pay a checkout, approve/decline a pushed prompt, buy goods by short code.
* **Public** (no auth): the hosted checkout page reads a payment's public summary and can push it to a phone.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, ClassVar

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.authentication import BearerSessionAuthentication
from apps.core.errors import BilyonError, Forbidden, NotFound
from apps.core.idempotency import idempotency_key, run_idempotent
from apps.core.middleware import request_id_var
from apps.core.stepup import require_step_up
from apps.core.throttle import hit
from apps.merchants import partners, services, team, webhooks
from apps.merchants.models import (
    ApiKey,
    ApiRequestLog,
    Merchant,
    Payment,
    WebhookDelivery,
    WebhookEndpoint,
    WebhookEvent,
)


@dataclass(frozen=True)
class MerchantContext:
    """request.auth for API-key calls: which business, and whether the key is live or test."""

    merchant: Merchant
    livemode: bool


# --- authentication -----------------------------------------------------------------------------------------------
class ApiKeyAuthentication(BaseAuthentication):
    """`Authorization: Bearer bsk_…` (secret key). Sets request.user = merchant owner, request.auth = Merchant."""

    def authenticate(self, request: Request) -> tuple[Any, Any] | None:
        parts = get_authorization_header(request).split()
        if len(parts) != 2 or parts[0].lower() != b"bearer" or not parts[1].startswith(b"bsk_"):
            return None
        try:
            m, key = services.authenticate_key(parts[1].decode())
        except Forbidden as exc:
            err = AuthenticationFailed(exc.message)
            err.bilyon_code = exc.code  # type: ignore[attr-defined]
            raise err from exc
        return m.owner, MerchantContext(m, key.livemode)

    def authenticate_header(self, request: Request) -> str:
        return 'Bearer realm="bilyon-merchant"'


class ApiKeyScheme(OpenApiAuthenticationExtension):
    target_class = "apps.merchants.views.ApiKeyAuthentication"
    name = "merchantSecretKey"

    def get_security_definition(self, auto_schema: Any) -> dict[str, str]:
        return {"type": "http", "scheme": "bearer", "description": "Merchant secret key (bsk_…)"}


def merchant_from(request: Request) -> Merchant:
    """The business this call is about: the API key's, the one named in `Bilyon-Business` (staff tills), or your own.
    Staff may only do what their role allows; anything a view doesn't list is for the owner."""
    if isinstance(request.auth, MerchantContext):
        return request.auth.merchant
    chosen = request.headers.get("Bilyon-Business", "")
    if not chosen:
        return services.merchant_of(request.user)
    try:
        m = Merchant.objects.select_related("owner").filter(id=uuid.UUID(chosen)).first()
    except ValueError:
        m = None
    role = team.role_of(request.user, m) if m else None
    if m is None or role is None:
        raise NotFound("You don't work at that business", code="BUSINESS_NOT_FOUND")
    team.require(role, getattr(request, "needs", "owner"))
    return m


def mode_from(request: Request) -> bool:
    """Live unless a test key is used, or the owner's session asks for test data (`Bilyon-Mode: test`)."""
    if isinstance(request.auth, MerchantContext):
        return request.auth.livemode
    return str(request.headers.get("Bilyon-Mode", request.query_params.get("mode", "live"))).lower() != "test"


class MerchantApiView(APIView):
    authentication_classes = [ApiKeyAuthentication, BearerSessionAuthentication]
    permission_classes = [IsAuthenticated]
    #: HTTP method -> team permission. Reading needs "view"; anything not listed is for the owner alone.
    team_perms: ClassVar[dict[str, str]] = {}
    log_calls = True  # show it under Developers, Logs

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        self._started = time.monotonic()
        request.needs = self.team_perms.get(request.method or "", "view" if request.method == "GET" else "owner")
        super().initial(request, *args, **kwargs)

    def finalize_response(self, request: Request, response: Response, *args: Any, **kwargs: Any) -> Response:
        """Record the call in the merchant's request log (shown under Developers → Logs)."""
        response = super().finalize_response(request, response, *args, **kwargs)
        try:
            m = merchant_from(request) if self.log_calls and request.user and request.user.is_authenticated else None
        except Exception:  # noqa: BLE001 - e.g. NOT_A_MERCHANT: nothing to log against
            m = None
        if m is not None:
            err = response.data.get("error", {}) if isinstance(getattr(response, "data", None), dict) else {}
            ApiRequestLog.objects.create(
                merchant=m, livemode=mode_from(request), method=request.method or "", path=request.path[:200],
                status=response.status_code, error_code=str(err.get("code", ""))[:40],
                duration_ms=int((time.monotonic() - getattr(self, "_started", time.monotonic())) * 1000),
                request_id=request_id_var.get()[:64],
                idempotency_key=request.headers.get("Idempotency-Key", "")[:128],
                source="api" if isinstance(request.auth, MerchantContext) else "app",
                ip=request.META.get("REMOTE_ADDR"))
        return response


class OwnerOnlyView(APIView):
    """Dashboard actions: owner's app session only (an API key cannot mint keys or webhooks)."""


def _valid(cls: type[serializers.Serializer], request: Request) -> dict[str, Any]:
    s = cls(data=request.data)
    s.is_valid(raise_exception=True)
    return dict(s.validated_data)


# --- serializers --------------------------------------------------------------------------------------------------
class CreateMerchantSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    category = serializers.ChoiceField(choices=Merchant.Category.choices, default=Merchant.Category.OTHER)


class UpdateMerchantSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80, required=False)
    category = serializers.ChoiceField(choices=Merchant.Category.choices, required=False)


class ShareSerializer(serializers.Serializer):
    partner = serializers.UUIDField(help_text="From GET /v1/partners")
    percent = serializers.FloatField(required=False, min_value=0.01, max_value=95)
    amount = serializers.IntegerField(required=False, min_value=1, help_text="Minor units, instead of a percentage")


class InitializeSerializer(serializers.Serializer):
    amount = serializers.IntegerField(min_value=1, max_value=10**12, help_text="Minor units (cents / santim)")
    currency = serializers.CharField(max_length=3)
    tx_ref = serializers.CharField(max_length=64, required=False)
    title = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    description = serializers.CharField(max_length=240, required=False, allow_blank=True, default="")
    callback_url = serializers.URLField(max_length=500, required=False, allow_blank=True, default="")
    return_url = serializers.URLField(max_length=500, required=False, allow_blank=True, default="")
    phone_number = serializers.CharField(max_length=24, required=False, allow_blank=True, default="")
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    customer_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    metadata = serializers.DictField(required=False, default=dict)
    ttl_seconds = serializers.IntegerField(required=False, allow_null=True)
    capture = serializers.ChoiceField(
        choices=Payment.Capture.choices, default=Payment.Capture.AUTOMATIC,
        help_text="manual: only set the customer's money aside, and charge it later (Bilyon wallets only)")
    shares = ShareSerializer(many=True, required=False, allow_null=True, default=None,
                             help_text="Partners who get part of this payment. Leave out to use the ones set to every sale")


class PushSerializer(serializers.Serializer):
    phone_number = serializers.CharField(max_length=24)


class RefundSerializer(serializers.Serializer):
    tx_ref = serializers.CharField(max_length=64)
    amount = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    reason = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")


class PayoutSerializer(serializers.Serializer):
    amount = serializers.IntegerField(min_value=1)
    currency = serializers.CharField(max_length=3)


class CaptureSerializer(serializers.Serializer):
    amount = serializers.IntegerField(min_value=1, required=False, allow_null=True, default=None)


class PartnerSerializer(serializers.Serializer):
    short_code = serializers.RegexField(r"^\d{6}$")
    percent = serializers.FloatField(required=False, allow_null=True, default=None)
    amount = serializers.IntegerField(required=False, allow_null=True, default=None)
    every_sale = serializers.BooleanField(default=False)


class AnswerSerializer(serializers.Serializer):
    accept = serializers.BooleanField()


class KeysSerializer(serializers.Serializer):
    revoke_existing = serializers.BooleanField(default=False)
    livemode = serializers.BooleanField(default=True)


class WebhookSerializer(serializers.Serializer):
    url = serializers.URLField(max_length=500)
    livemode = serializers.BooleanField(default=True)
    events = serializers.ListField(child=serializers.ChoiceField(choices=webhooks.EVENT_TYPES), required=False,
                                   default=list)


class BuyGoodsSerializer(serializers.Serializer):
    short_code = serializers.RegexField(r"^\d{6}$")
    amount = serializers.IntegerField(min_value=1)
    currency = serializers.CharField(max_length=3)
    reference = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")


# --- merchant account (owner session) -----------------------------------------------------------------------------
def _dashboard(request: Request, m: Merchant) -> dict[str, Any]:
    from apps.settlements import bulk

    waiting = bulk.waiting_for(request.user) if request.user.id == m.owner_id else 0
    return {**services.dashboard(m, mode_from(request)), "lists_to_approve": waiting}


class MerchantsView(OwnerOnlyView):
    @extend_schema(request=CreateMerchantSerializer, summary="Open a business account (gets a 6-digit short code)")
    def post(self, request: Request) -> Response:
        d = _valid(CreateMerchantSerializer, request)
        m = services.create_merchant(request.user, d["name"], d["category"])
        return Response(_dashboard(request, m), status=201)


class BusinessesView(APIView):
    @extend_schema(summary="Businesses I own or work at, and what I may do there")
    def get(self, request: Request) -> Response:
        return Response({"items": [
            {"id": str(m.id), "name": m.name, "short_code": m.short_code, "role": role.lower(),
             "role_label": team.ROLE_LABELS[role], "verified": m.verified_at is not None,
             "can": [p for p in team.PERMISSIONS if team.can(role, p)]}
            for m, role in team.businesses_for(request.user) if m.status == Merchant.Status.ACTIVE]})


class MyMerchantView(MerchantApiView):
    log_calls = False

    @extend_schema(summary="Business dashboard: today's sales, 7-day series, balances")
    def get(self, request: Request) -> Response:
        return Response(_dashboard(request, merchant_from(request)))

    @extend_schema(request=UpdateMerchantSerializer, summary="Rename or recategorise my business")
    def patch(self, request: Request) -> Response:
        d = _valid(UpdateMerchantSerializer, request)
        if isinstance(request.auth, MerchantContext):
            raise Forbidden("Change your business details in the app or the dashboard", code="SESSION_REQUIRED")
        return Response(_dashboard(request, services.update_profile(merchant_from(request), d)))


class KeysView(OwnerOnlyView):
    @extend_schema(summary="My API keys (secrets are never shown again)")
    def get(self, request: Request) -> Response:
        m = services.merchant_of(request.user)
        return Response({"items": [services.key_out(k) for k in
                                   ApiKey.objects.filter(merchant=m).order_by("-created_at")[:20]]})

    @extend_schema(request=KeysSerializer, summary="Create a secret key (shown once)")
    def post(self, request: Request) -> Response:
        d = _valid(KeysSerializer, request)
        return Response(services.create_keys(services.merchant_of(request.user), d["revoke_existing"],
                                             d["livemode"]), status=201)


class KeyDetailView(OwnerOnlyView):
    @extend_schema(request=None, summary="Revoke an API key")
    def delete(self, request: Request, key_id: uuid.UUID) -> Response:
        from django.utils import timezone

        m = services.merchant_of(request.user)
        if not ApiKey.objects.filter(merchant=m, id=key_id, revoked_at__isnull=True).update(revoked_at=timezone.now()):
            raise NotFound("Key not found", code="KEY_NOT_FOUND")
        return Response(status=204)


class WebhooksView(OwnerOnlyView):
    @extend_schema(summary="My webhook endpoints")
    def get(self, request: Request) -> Response:
        m = services.merchant_of(request.user)
        return Response({"items": [webhooks.endpoint_out(e) for e in
                                   WebhookEndpoint.objects.filter(merchant=m).order_by("-created_at")],
                         "event_types": webhooks.EVENT_TYPES})

    @extend_schema(request=WebhookSerializer, summary="Add a webhook endpoint (signing secret shown once)")
    def post(self, request: Request) -> Response:
        d = _valid(WebhookSerializer, request)
        m = services.merchant_of(request.user)
        if WebhookEndpoint.objects.filter(merchant=m).count() >= 10:
            raise BilyonError("At most 10 webhook endpoints", code="WEBHOOK_LIMIT")
        ep = WebhookEndpoint.objects.create(merchant=m, url=webhooks.validate_url(d["url"]), livemode=d["livemode"],
                                            secret=webhooks.new_secret(), events=d["events"])
        return Response(webhooks.endpoint_out(ep, reveal_secret=True), status=201)


class WebhookDetailView(OwnerOnlyView):
    @extend_schema(request=None, summary="Delete a webhook endpoint")
    def delete(self, request: Request, webhook_id: uuid.UUID) -> Response:
        m = services.merchant_of(request.user)
        if not WebhookEndpoint.objects.filter(merchant=m, id=webhook_id).delete()[0]:
            raise NotFound("Webhook not found", code="WEBHOOK_NOT_FOUND")
        return Response(status=204)


class WebhookTestView(OwnerOnlyView):
    @extend_schema(request=None, summary="Send a signed test.ping to this endpoint now")
    def post(self, request: Request, webhook_id: uuid.UUID) -> Response:
        from django.db import transaction

        m = services.merchant_of(request.user)
        ep = WebhookEndpoint.objects.filter(merchant=m, id=webhook_id).first()
        if ep is None:
            raise NotFound("Webhook not found", code="WEBHOOK_NOT_FOUND")
        with transaction.atomic():
            ev = webhooks.emit(m, "test.ping", {"message": "Hello from Bilyon", "endpoint_id": str(ep.id)},
                               livemode=ep.livemode)
            ev.deliveries.exclude(endpoint=ep).delete()
        webhooks.deliver_due()
        d = WebhookDelivery.objects.select_related("event").filter(event=ev).first()
        return Response(webhooks.delivery_out(d) if d else {})


class DeliveriesView(OwnerOnlyView):
    @extend_schema(summary="Recent webhook and callback deliveries")
    def get(self, request: Request) -> Response:
        m = services.merchant_of(request.user)
        rows = (WebhookDelivery.objects.select_related("event").filter(event__merchant=m,
                                                                       event__livemode=mode_from(request))
                .order_by("-created_at")[:100])
        return Response({"items": [webhooks.delivery_out(d) for d in rows]})


class DeliveryRetryView(OwnerOnlyView):
    @extend_schema(request=None, summary="Retry a delivery now")
    def post(self, request: Request, delivery_id: int) -> Response:
        m = services.merchant_of(request.user)
        d = WebhookDelivery.objects.select_related("event").filter(event__merchant=m, id=delivery_id).first()
        if d is None:
            raise NotFound("Delivery not found", code="DELIVERY_NOT_FOUND")
        webhooks.retry(d)
        webhooks.deliver_due()
        d.refresh_from_db()
        return Response(webhooks.delivery_out(d))


class PayoutView(OwnerOnlyView):
    @extend_schema(request=PayoutSerializer, summary="Move business balance to my wallet (Idempotency-Key)")
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        d = _valid(PayoutSerializer, request)
        m = services.merchant_of(request.user)
        _, data = run_idempotent(request.user, "merchant_payout", key, d,
                                 lambda: services.payout(m, d["amount"], d["currency"], key))
        return Response(data)


# --- merchant API (secret key or owner session) -------------------------------------------------------------------
class InitializeView(MerchantApiView):
    team_perms: ClassVar[dict[str, str]] = {"POST": "accept"}

    @extend_schema(request=InitializeSerializer, summary="Create a payment; returns checkout_url, QR and deep link",
                   operation_id="checkout_initialize")
    def post(self, request: Request) -> Response:
        d = _valid(InitializeSerializer, request)
        p = services.initialize(merchant_from(request), amount=d["amount"], currency=d["currency"],
                                tx_ref=d.get("tx_ref"), title=d["title"], description=d["description"],
                                callback_url=d["callback_url"], return_url=d["return_url"],
                                customer_phone=d["phone_number"], customer_email=d["email"],
                                customer_name=d["customer_name"], metadata=d["metadata"],
                                ttl_seconds=d.get("ttl_seconds"), livemode=mode_from(request),
                                capture_method=d["capture"], shares=d["shares"])
        return Response(services.out(p), status=201)


class VerifyView(MerchantApiView):
    @extend_schema(summary="Verify a payment by your tx_ref (always do this before delivering goods)",
                   operation_id="checkout_verify")
    def get(self, request: Request, tx_ref: str) -> Response:
        m = merchant_from(request)
        services.expire_due()
        return Response(services.out(services.get_for_merchant(m, tx_ref, mode_from(request))))


class PushView(MerchantApiView):
    team_perms: ClassVar[dict[str, str]] = {"POST": "accept"}

    @extend_schema(request=PushSerializer, summary="Push the payment to a customer's phone for PIN approval",
                   operation_id="checkout_push")
    def post(self, request: Request, tx_ref: str) -> Response:
        d = _valid(PushSerializer, request)
        return Response(services.out(services.push(merchant_from(request), tx_ref, d["phone_number"],
                                                   mode_from(request))))


class CaptureView(MerchantApiView):
    team_perms: ClassVar[dict[str, str]] = {"POST": "accept"}

    @extend_schema(request=CaptureSerializer, operation_id="checkout_capture",
                   summary="Charge a payment you set aside earlier: all of it, or less (the rest goes back at once)")
    def post(self, request: Request, tx_ref: str) -> Response:
        d = _valid(CaptureSerializer, request)
        return Response(services.out(services.capture(merchant_from(request), tx_ref, d["amount"], mode_from(request))))


class PartnersView(MerchantApiView):
    @extend_schema(summary="Partners who share my sales, and invitations to share others'", operation_id="partners_list")
    def get(self, request: Request) -> Response:
        m = merchant_from(request)
        mine = m.partners.exclude(status="ENDED").select_related("business", "merchant").order_by("-created_at")
        theirs = m.partner_of.exclude(status="ENDED").select_related("business", "merchant").order_by("-created_at")
        return Response({"items": [partners.out(p) for p in mine], "partner_of": [partners.out(p) for p in theirs]})

    @extend_schema(request=PartnerSerializer, summary="Invite a business to share my sales", operation_id="partners_invite")
    def post(self, request: Request) -> Response:
        d = _valid(PartnerSerializer, request)
        p = partners.invite(merchant_from(request), d["short_code"], percent=d["percent"], amount=d["amount"],
                            every_sale=d["every_sale"])
        return Response(partners.out(p), status=201)


class PartnerDetailView(MerchantApiView):
    @extend_schema(request=AnswerSerializer, summary="Accept or refuse an invitation", operation_id="partners_answer")
    def post(self, request: Request, partner_id: uuid.UUID) -> Response:
        d = _valid(AnswerSerializer, request)
        return Response(partners.out(partners.answer(merchant_from(request), partner_id, d["accept"])))

    @extend_schema(request=None, summary="Stop sharing (either side can)", operation_id="partners_end")
    def delete(self, request: Request, partner_id: uuid.UUID) -> Response:
        partners.end(merchant_from(request), partner_id)
        return Response(status=204)


class CancelView(MerchantApiView):
    team_perms: ClassVar[dict[str, str]] = {"POST": "accept"}

    @extend_schema(request=None, summary="Cancel a pending payment, or let go of one you set aside",
                   operation_id="checkout_cancel")
    def post(self, request: Request, tx_ref: str) -> Response:
        return Response(services.out(services.cancel(merchant_from(request), tx_ref, mode_from(request))))


class RefundsView(MerchantApiView):
    team_perms: ClassVar[dict[str, str]] = {"POST": "refund"}

    @extend_schema(request=RefundSerializer, summary="Refund a payment, fully or partly (Idempotency-Key)")
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        d = _valid(RefundSerializer, request)
        m = merchant_from(request)
        live = mode_from(request)

        def run() -> dict[str, Any]:
            return services.refund_out(services.refund(m, d["tx_ref"], d.get("amount"), d["reason"], live))

        status, data = run_idempotent(m.owner, "merchant_refund" if live else "merchant_refund_t", key, d, run,
                                      status_code=201)
        return Response(data, status=status)


class PaymentsView(MerchantApiView):
    @extend_schema(parameters=[OpenApiParameter("status", str), OpenApiParameter("q", str),
                               OpenApiParameter("before", str), OpenApiParameter("limit", int)],
                   summary="List payments (newest first)", operation_id="merchant_payments_list")
    def get(self, request: Request) -> Response:
        m = merchant_from(request)
        services.expire_due()
        rows = services.listing(m, request.query_params.get("status"), request.query_params.get("q"),
                                int(request.query_params.get("limit", 50)), request.query_params.get("before"),
                                livemode=mode_from(request))
        return Response({"items": [services.out(p) for p in rows],
                         "next_before": str(rows[-1].id) if len(rows) >= int(request.query_params.get("limit", 50))
                         else None})


# --- customers (app session) --------------------------------------------------------------------------------------
class LookupMerchantView(APIView):
    @extend_schema(summary="Find a merchant by short code (before paying)")
    def get(self, request: Request, short_code: str) -> Response:
        return Response(services.merchant_public(services.lookup(short_code)))


class CustomerPaymentView(APIView):
    @extend_schema(summary="A checkout as the customer sees it", operation_id="pay_checkout_get")
    def get(self, request: Request, payment_id: uuid.UUID) -> Response:
        p = services.get_public(payment_id)
        if p.customer_id and p.customer_id != request.user.id:
            raise NotFound("Payment not found", code="PAYMENT_NOT_FOUND")
        return Response(services.out(p))


class ConfirmView(APIView):
    @extend_schema(request=None, summary="Pay a checkout (Idempotency-Key; PIN / biometric confirmation)")
    def post(self, request: Request, payment_id: uuid.UUID) -> Response:
        key = idempotency_key(request)
        p = services.get_public(payment_id)
        require_step_up(request.user, p.amount, {"type": "merchant_payment", "payment_id": str(p.id),
                                                 "amount": p.amount, "currency": p.currency},
                        request.headers.get("X-Step-Up-Token"), force=True)

        def run() -> dict[str, Any]:
            return services.out(services.confirm(request.user, payment_id, key))

        _, data = run_idempotent(request.user, "merchant_confirm", key, {"payment_id": str(payment_id)}, run)
        return Response(data)


class DeclineView(APIView):
    @extend_schema(request=None, summary="Decline a payment pushed to my phone")
    def post(self, request: Request, payment_id: uuid.UUID) -> Response:
        return Response(services.out(services.decline(request.user, payment_id)))


class PromptsView(APIView):
    @extend_schema(summary="Payments merchants have pushed to me that are waiting for approval")
    def get(self, request: Request) -> Response:
        return Response({"items": [services.out(p) for p in services.pending_prompts(request.user)]})


class BuyGoodsView(APIView):
    @extend_schema(request=BuyGoodsSerializer, summary="Pay a merchant by short code (Idempotency-Key + PIN)")
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        d = _valid(BuyGoodsSerializer, request)
        require_step_up(request.user, d["amount"], {"type": "buy_goods", "short_code": d["short_code"],
                                                    "amount": d["amount"], "currency": d["currency"].upper(),
                                                    "key": key}, request.headers.get("X-Step-Up-Token"))

        def run() -> dict[str, Any]:
            return services.out(services.buy_goods(request.user, d["short_code"], d["amount"], d["currency"],
                                                   d["reference"], key))

        _, data = run_idempotent(request.user, "buy_goods", key, d, run)
        return Response(data)


# --- public (hosted checkout page) --------------------------------------------------------------------------------
class PublicView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]


class PublicPaymentView(PublicView):
    @extend_schema(summary="Public summary of a checkout (for the hosted page)", operation_id="public_checkout_get")
    def get(self, request: Request, payment_id: uuid.UUID) -> Response:
        from apps.merchants.hosted import public_out
        from apps.methods import services as methods

        p = services.get_public(payment_id)
        attempt = p.attempts.first()
        if attempt is not None and attempt.status == "WAITING":
            methods.check(attempt.id)  # asks the provider, but not on every poll
            p.refresh_from_db()
        return Response(public_out(p))


class PublicPushView(PublicView):
    throttle_scope = "auth"

    @extend_schema(request=PushSerializer, summary="Hosted page: send this payment to my phone",
                   operation_id="public_checkout_push")
    def post(self, request: Request, payment_id: uuid.UUID) -> Response:
        from apps.accounts.phone import normalize_phone

        d = _valid(PushSerializer, request)
        p = services.get_public(payment_id)
        if p.status != Payment.Status.PENDING:
            raise BilyonError("This payment is no longer pending", code="PAYMENT_NOT_PENDING")
        phone = normalize_phone(d["phone_number"])
        hit(f"prompt:{phone}", 6, 3600, "That number got a lot of requests. Try again in an hour.")
        try:
            services.push(p.merchant, p.tx_ref, phone, p.livemode)
        except BilyonError as exc:
            # nobody learns from this page whether a number has a wallet, or whose it is
            if exc.code not in ("CUSTOMER_NOT_FOUND", "PAY_SELF", "PAYMENT_ASSIGNED"):
                raise
        return Response({"status": "sent", "livemode": p.livemode})


class CustomersView(MerchantApiView):
    @extend_schema(parameters=[OpenApiParameter("q", str)], summary="Customers who paid, with lifetime value",
                   operation_id="merchant_customers_list")
    def get(self, request: Request) -> Response:
        return Response({"items": services.customers(merchant_from(request), mode_from(request),
                                                     request.query_params.get("q"))})


class EventsView(MerchantApiView):
    @extend_schema(summary="Recent events (what webhooks were sent about)", operation_id="merchant_events_list")
    def get(self, request: Request) -> Response:
        m = merchant_from(request)
        rows = WebhookEvent.objects.filter(merchant=m, livemode=mode_from(request)).order_by("-created_at")[:100]
        return Response({"items": [{"id": str(e.id), "type": e.type, "created_at": e.created_at.isoformat(),
                                    "data": e.payload.get("data", {})} for e in rows]})


class RequestLogsView(OwnerOnlyView):
    @extend_schema(summary="API request log", operation_id="merchant_logs_list")
    def get(self, request: Request) -> Response:
        m = services.merchant_of(request.user)
        rows = ApiRequestLog.objects.filter(merchant=m, livemode=mode_from(request)).order_by("-created_at")[:100]
        return Response({"items": [{"id": r.id, "method": r.method, "path": r.path, "status": r.status,
                                    "duration_ms": r.duration_ms, "error_code": r.error_code or None,
                                    "source": r.source, "request_id": r.request_id or None,
                                    "idempotency_key": r.idempotency_key or None,
                                    "created_at": r.created_at.isoformat()} for r in rows]})


class SimulateSerializer(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=["success", "decline"])


class PublicSimulateView(PublicView):
    throttle_scope = "auth"

    @extend_schema(request=SimulateSerializer, summary="Test mode: complete a test payment (success / decline)",
                   operation_id="public_checkout_simulate")
    def post(self, request: Request, payment_id: uuid.UUID) -> Response:
        d = _valid(SimulateSerializer, request)
        return Response(services.out(services.simulate(payment_id, d["outcome"])))
