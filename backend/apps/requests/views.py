from __future__ import annotations

import uuid

from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.services import get_user_by_handle
from apps.core.idempotency import idempotency_key, run_idempotent
from apps.core.stepup import require_step_up
from apps.requests import services
from apps.requests.models import PaymentRequest


class CreateRequestSerializer(serializers.Serializer):
    from_handle = serializers.CharField(max_length=40)
    amount = serializers.IntegerField(min_value=1)
    currency = serializers.CharField(max_length=3)
    memo = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")
    ttl_seconds = serializers.IntegerField(required=False, allow_null=True)


class RequestsView(APIView):
    @extend_schema(request=CreateRequestSerializer, summary="Request money from an @handle")
    def post(self, request: Request) -> Response:
        s = CreateRequestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        r = services.create(request.user, get_user_by_handle(d["from_handle"]), d["amount"], d["currency"],
                            d["memo"], d.get("ttl_seconds"))
        return Response(services.out(r, request.user.id), status=201)

    @extend_schema(parameters=[OpenApiParameter("direction", str, enum=["incoming", "outgoing"]),
                               OpenApiParameter("status", str, enum=[s.value for s in PaymentRequest.Status])],
                   summary="My payment requests (inbox and sent)")
    def get(self, request: Request) -> Response:
        rows = services.listing(request.user, request.query_params.get("direction"),
                                request.query_params.get("status"))
        return Response({"items": [services.out(r, request.user.id) for r in rows]})


class PayRequestView(APIView):
    @extend_schema(request=None, summary="Pay a request (Idempotency-Key; always confirmed)")
    def post(self, request: Request, request_id: uuid.UUID) -> Response:
        key = idempotency_key(request)
        r = PaymentRequest.objects.filter(id=request_id, payer=request.user).first()
        if r is not None and r.status == PaymentRequest.Status.PENDING and r.expires_at > timezone.now():
            # Always confirmed, however small: somebody else started this, and asking for money is the oldest trick.
            require_step_up(request.user, r.amount, {"type": "request", "request_id": str(r.id), "amount": r.amount,
                                                     "currency": r.currency},
                            request.headers.get("X-Step-Up-Token"), force=True)

        def run() -> dict[str, object]:
            return services.out(services.pay(request.user, request_id, key), request.user.id)

        _, out = run_idempotent(request.user, "request_pay", key, {"request_id": str(request_id)}, run)
        return Response(out)


class DeclineRequestView(APIView):
    @extend_schema(request=None, summary="Decline a request addressed to me")
    def post(self, request: Request, request_id: uuid.UUID) -> Response:
        return Response(services.out(services.respond(request.user, request_id, "decline"), request.user.id))


class CancelRequestView(APIView):
    @extend_schema(request=None, summary="Cancel a request I sent")
    def post(self, request: Request, request_id: uuid.UUID) -> Response:
        return Response(services.out(services.respond(request.user, request_id, "cancel"), request.user.id))
