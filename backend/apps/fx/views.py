from __future__ import annotations

import uuid

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.currency import validate_currency
from apps.core.idempotency import idempotency_key, run_idempotent
from apps.core.stepup import require_step_up
from apps.fx import services
from apps.fx.rates import RATE_Q, get_rate_provider


class QuoteRequestSerializer(serializers.Serializer):
    sell_currency = serializers.CharField(max_length=3)
    buy_currency = serializers.CharField(max_length=3)
    sell_amount = serializers.IntegerField(required=False, allow_null=True)
    buy_amount = serializers.IntegerField(required=False, allow_null=True)


class RatesView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(parameters=[OpenApiParameter("base", str, default="USD")], summary="Mid-market rates")
    def get(self, request: Request) -> Response:
        base = validate_currency(request.query_params.get("base", "USD"))
        usd = get_rate_provider().usd_rates()
        return Response({"base": base, "rates": {c: str((r / usd[base]).quantize(RATE_Q)) for c, r in usd.items()}})


class QuoteView(APIView):
    @extend_schema(request=QuoteRequestSerializer, summary="Lock a mid-market rate (TTL-bound quote)")
    def post(self, request: Request) -> Response:
        s = QuoteRequestSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        q = services.create_quote(user_id=request.user.id, sell=d["sell_currency"], buy=d["buy_currency"],
                                  sell_amount=d.get("sell_amount"), buy_amount=d.get("buy_amount"))
        return Response(services.quote_out(q), status=201)


class ExecuteQuoteView(APIView):
    @extend_schema(request=None, summary="Execute a locked quote (Idempotency-Key required)")
    def post(self, request: Request, quote_id: uuid.UUID) -> Response:
        key = idempotency_key(request)
        services.expire_if_stale(quote_id)

        def run() -> dict[str, object]:
            q = services.lock_quote(quote_id, request.user.id)
            require_step_up(request.user, q.sell_amount,
                            {"type": "fx", "quote_id": str(quote_id), "amount": q.sell_amount,
                             "currency": q.sell_currency, "idempotency_key": key},
                            request.headers.get("X-Step-Up-Token"))
            entry = services.execute_quote(quote=q, payee_id=None, idempotency_key=f"{request.user.id}:{key}")
            return {"entry_id": str(entry.id), "quote": services.quote_out(q)}

        _, out = run_idempotent(request.user, "fx_execute", key, {"quote_id": str(quote_id)}, run)
        return Response(out)

