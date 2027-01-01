from __future__ import annotations

import uuid
from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agents import services
from apps.agents.models import Withdrawal
from apps.core.idempotency import idempotency_key, run_idempotent
from apps.core.stepup import require_step_up


def _valid(cls: type[serializers.Serializer], request: Request) -> dict[str, Any]:
    s = cls(data=request.data)
    s.is_valid(raise_exception=True)
    return dict(s.validated_data)


class CashAmountSerializer(serializers.Serializer):
    amount = serializers.IntegerField(min_value=1, max_value=100_000_000)


class CashInSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)
    amount = serializers.IntegerField(min_value=1, max_value=100_000_000)


class RedeemSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=20)
    code = serializers.RegexField(r"^\d{6}$")


# --- customer -------------------------------------------------------------------------------------------------------
class WithdrawalsView(APIView):
    @extend_schema(summary="My cash-out codes", operation_id="cashout_list")
    def get(self, request: Request) -> Response:
        rows = Withdrawal.objects.filter(customer=request.user).select_related("agent").order_by("-created_at")[:50]
        return Response(
            {
                "items": [services.withdrawal_out(w) for w in rows],
                "fee_rules": services.fee_rules(),
            }
        )

    @extend_schema(
        request=CashAmountSerializer,
        summary="Create a cash-out code for an agent (PIN, Idempotency-Key)",
        operation_id="cashout_create",
    )
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        d = _valid(CashAmountSerializer, request)
        fee = services.cashout_fee(d["amount"])
        require_step_up(
            request.user,
            d["amount"] + fee,
            {"type": "cash_out", "amount": d["amount"], "fee": fee, "currency": "ETB", "key": key},
            request.headers.get("X-Step-Up-Token"),
        )

        def run() -> dict[str, Any]:
            w, code = services.create_withdrawal(request.user, d["amount"], key)
            return services.withdrawal_out(w, code)

        status, data = run_idempotent(
            request.user, "cash_out", key, d, run, status_code=201, redact=lambda r: {**r, "code": None}
        )
        return Response(data, status=status)


class WithdrawalCancelView(APIView):
    @extend_schema(
        request=None, summary="Cancel my cash-out code (money returns at once)", operation_id="cashout_cancel"
    )
    def post(self, request: Request, withdrawal_id: uuid.UUID) -> Response:
        return Response(services.withdrawal_out(services.cancel_withdrawal(request.user, withdrawal_id)))


# --- agent ----------------------------------------------------------------------------------------------------------
class AgentMeView(APIView):
    @extend_schema(summary="My agent account: float, today's totals, commission", operation_id="agent_me")
    def get(self, request: Request) -> Response:
        a = services.agent_of(request.user)
        return Response(
            {
                **services.agent_out(a),
                "recent": [services.tx_out(t) for t in a.transactions.select_related("customer")[:30]],
            }
        )


class AgentFloatView(APIView):
    @extend_schema(
        request=CashAmountSerializer,
        summary="Top up float from my wallet (Idempotency-Key)",
        operation_id="agent_float_topup",
    )
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        d = _valid(CashAmountSerializer, request)
        a = services.agent_of(request.user)
        _, data = run_idempotent(
            request.user,
            "agent_float",
            key,
            d,
            lambda: services.tx_out(services.topup_float(a, d["amount"], key)),
            status_code=201,
        )
        return Response({**data, "float": services.float_account(a).balance}, status=201)


class AgentCashInView(APIView):
    @extend_schema(
        request=CashInSerializer,
        summary="Cash in: customer gives cash, gets e-money (PIN, Idempotency-Key)",
        operation_id="agent_cash_in",
    )
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        d = _valid(CashInSerializer, request)
        a = services.agent_of(request.user)
        require_step_up(
            request.user,
            d["amount"],
            {"type": "cash_in", "phone": d["phone"], "amount": d["amount"], "currency": "ETB", "key": key},
            request.headers.get("X-Step-Up-Token"),
        )
        status, data = run_idempotent(
            request.user,
            "agent_cash_in",
            key,
            d,
            lambda: services.tx_out(services.cash_in(a, d["phone"], d["amount"], key)),
            status_code=201,
        )
        return Response(data, status=status)


class AgentCashOutView(APIView):
    @extend_schema(
        request=RedeemSerializer,
        summary="Cash out: redeem the customer's code, then hand over the cash",
        operation_id="agent_cash_out",
    )
    def post(self, request: Request) -> Response:
        d = _valid(RedeemSerializer, request)
        w = services.redeem(services.agent_of(request.user), d["phone"], d["code"])
        return Response({**services.withdrawal_out(w), "customer": w.customer.display_name, "give_cash": w.amount})
