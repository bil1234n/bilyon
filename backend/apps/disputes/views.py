from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import NotFound
from apps.disputes import services
from apps.disputes.models import Dispute
from apps.merchants.models import Payment
from apps.merchants.views import MerchantApiView, merchant_from, mode_from


def _valid(cls: type[serializers.Serializer], request: Request) -> dict[str, Any]:
    s = cls(data=request.data)
    s.is_valid(raise_exception=True)
    return dict(s.validated_data)


class OpenSerializer(serializers.Serializer):
    payment_id = serializers.UUIDField()
    reason = serializers.ChoiceField(choices=[r.lower() for r in services.REASONS] + list(services.REASONS))
    note = serializers.CharField(max_length=1000)
    amount = serializers.IntegerField(required=False, min_value=1)


class RespondSerializer(serializers.Serializer):
    response = serializers.CharField(max_length=2000)
    evidence = serializers.DictField(child=serializers.CharField(max_length=200, allow_blank=True), required=False)


def _qs() -> Any:
    return Dispute.objects.select_related("payment", "merchant", "customer").order_by("-created_at")


# --- customer (app session) -----------------------------------------------------------------------------------------
class MyPaymentsView(APIView):
    @extend_schema(summary="My payments to businesses (receipts; dispute status)", operation_id="my_merchant_payments")
    def get(self, request: Request) -> Response:
        window = timezone.now() - timedelta(days=settings.BILYON["DISPUTE_WINDOW_DAYS"])
        rows = (
            Payment.objects.filter(customer=request.user, livemode=True, status=Payment.Status.SUCCEEDED)
            .select_related("merchant")
            .order_by("-paid_at")[:100]
        )
        open_by_payment = {
            d.payment_id: d
            for d in Dispute.objects.filter(customer=request.user, payment__in=rows).exclude(
                status=Dispute.Status.WITHDRAWN
            )
        }
        items = []
        for p in rows:
            d = open_by_payment.get(p.id)
            items.append(
                {
                    "id": str(p.id),
                    "ref_id": p.ref_id,
                    "merchant": p.merchant.name,
                    "title": p.title,
                    "amount": p.amount,
                    "amount_refunded": p.amount_refunded,
                    "currency": p.currency,
                    "paid_at": p.paid_at.isoformat() if p.paid_at else None,
                    "disputable": d is None
                    and p.paid_at is not None
                    and p.paid_at >= window
                    and p.amount > p.amount_refunded,
                    "dispute": {"id": str(d.id), "status": d.status.lower()} if d else None,
                }
            )
        return Response(
            {"items": items, "reasons": [{"code": k.lower(), "label": v} for k, v in services.REASONS.items()]}
        )


class MyDisputesView(APIView):
    @extend_schema(summary="My disputes", operation_id="my_disputes_list")
    def get(self, request: Request) -> Response:
        return Response({"items": [services.out(d, "customer") for d in _qs().filter(customer=request.user)[:100]]})

    @extend_schema(request=OpenSerializer, summary="Dispute a payment to a business", operation_id="dispute_open")
    def post(self, request: Request) -> Response:
        d = _valid(OpenSerializer, request)
        dispute = services.open_dispute(request.user, d["payment_id"], d["reason"], d["note"], d.get("amount"))
        return Response(services.out(dispute, "customer"), status=201)


class MyDisputeDetailView(APIView):
    @extend_schema(summary="My dispute", operation_id="my_dispute_get")
    def get(self, request: Request, dispute_id: uuid.UUID) -> Response:
        d = _qs().filter(id=dispute_id, customer=request.user).first()
        if d is None:
            raise NotFound("Dispute not found", code="DISPUTE_NOT_FOUND")
        return Response(services.out(d, "customer"))


class MyDisputeWithdrawView(APIView):
    @extend_schema(request=None, summary="Withdraw my dispute", operation_id="dispute_withdraw")
    def post(self, request: Request, dispute_id: uuid.UUID) -> Response:
        return Response(services.out(services.withdraw(request.user, dispute_id), "customer"))


# --- merchant (secret key or owner session; disputes are live-mode only) ---------------------------------------------
class DisputesView(MerchantApiView):
    @extend_schema(summary="Disputes against my payments", operation_id="merchant_disputes_list")
    def get(self, request: Request) -> Response:
        if not mode_from(request):
            return Response({"items": []})
        qs = _qs().filter(merchant=merchant_from(request))
        if st := request.query_params.get("status"):
            qs = qs.filter(status=st.upper())
        return Response({"items": [services.out(d) for d in qs[:100]]})


class DisputeDetailView(MerchantApiView):
    @extend_schema(summary="A dispute", operation_id="merchant_dispute_get")
    def get(self, request: Request, dispute_id: uuid.UUID) -> Response:
        d = _qs().filter(id=dispute_id, merchant=merchant_from(request)).first()
        if d is None:
            raise NotFound("Dispute not found", code="DISPUTE_NOT_FOUND")
        return Response(services.out(d))


class DisputeRespondView(MerchantApiView):
    @extend_schema(
        request=RespondSerializer,
        summary="Respond to a dispute with your side and evidence",
        operation_id="merchant_dispute_respond",
    )
    def post(self, request: Request, dispute_id: uuid.UUID) -> Response:
        d = _valid(RespondSerializer, request)
        return Response(
            services.out(services.respond(merchant_from(request), dispute_id, d["response"], d.get("evidence")))
        )


class DisputeAcceptView(MerchantApiView):
    @extend_schema(
        request=None, summary="Accept a dispute (refunds the customer)", operation_id="merchant_dispute_accept"
    )
    def post(self, request: Request, dispute_id: uuid.UUID) -> Response:
        return Response(services.out(services.accept(merchant_from(request), dispute_id)))
