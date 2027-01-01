"""Bills & airtime API."""

from __future__ import annotations

import uuid
from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bills import services
from apps.bills.models import BillPayment, SavedBiller
from apps.core.errors import NotFound
from apps.core.idempotency import idempotency_key, run_idempotent
from apps.core.stepup import require_step_up


class LookupSerializer(serializers.Serializer):
    biller = serializers.CharField(max_length=32)
    account_number = serializers.CharField(max_length=40)


class PaySerializer(LookupSerializer):
    amount = serializers.IntegerField(min_value=1)
    save_as = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")


class SaveSerializer(LookupSerializer):
    nickname = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")


def _valid(cls: type[serializers.Serializer], request: Request) -> dict[str, Any]:
    s = cls(data=request.data)
    s.is_valid(raise_exception=True)
    return dict(s.validated_data)


class BillersView(APIView):
    @extend_schema(summary="Billers and airtime providers", operation_id="billers_list")
    def get(self, request: Request) -> Response:
        return Response({"items": services.catalog()})


class BillLookupView(APIView):
    @extend_schema(request=LookupSerializer, summary="Check an account (name, amount due)", operation_id="bills_lookup")
    def post(self, request: Request) -> Response:
        d = _valid(LookupSerializer, request)
        return Response(services.lookup(d["biller"], d["account_number"]))


class BillsView(APIView):
    @extend_schema(summary="My bill and airtime payments", operation_id="bills_list")
    def get(self, request: Request) -> Response:
        rows = BillPayment.objects.filter(user=request.user).order_by("-created_at")[:100]
        return Response({"items": [services.out(b) for b in rows]})

    @extend_schema(
        request=PaySerializer, summary="Pay a bill / buy airtime (Idempotency-Key + PIN)", operation_id="bills_pay"
    )
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        d = _valid(PaySerializer, request)
        require_step_up(
            request.user,
            d["amount"],
            {
                "type": "bill",
                "biller": d["biller"],
                "account": d["account_number"],
                "amount": d["amount"],
                "currency": "ETB",
                "key": key,
            },
            request.headers.get("X-Step-Up-Token"),
        )

        def run() -> dict[str, Any]:
            bp = services.pay(request.user, d["biller"], d["account_number"], d["amount"], key)
            if d["save_as"]:
                services.save(request.user, d["biller"], d["account_number"], d["save_as"])
            return services.out(bp)

        status, data = run_idempotent(request.user, "bill_pay", key, d, run, status_code=201)
        if data.get("id"):  # a replay returns the payment as it is *now* (a pending bill may have settled since)
            current = BillPayment.objects.filter(id=data["id"], user=request.user).first()
            if current:
                replay = {"idempotent_replay": True} if data.get("idempotent_replay") else {}
                data = {**services.out(current), **replay}
        return Response(data, status=202 if data.get("status") == "pending" else status)


class SavedBillersView(APIView):
    @extend_schema(summary="Saved billers", operation_id="saved_billers_list")
    def get(self, request: Request) -> Response:
        rows = SavedBiller.objects.filter(user=request.user).order_by("-created_at")
        return Response({"items": [services.saved_out(s) for s in rows]})

    @extend_schema(request=SaveSerializer, summary="Save a biller account", operation_id="saved_billers_create")
    def post(self, request: Request) -> Response:
        d = _valid(SaveSerializer, request)
        return Response(
            services.saved_out(services.save(request.user, d["biller"], d["account_number"], d["nickname"])), status=201
        )


class SavedBillerDetailView(APIView):
    @extend_schema(request=None, summary="Remove a saved biller", operation_id="saved_billers_delete")
    def delete(self, request: Request, saved_id: uuid.UUID) -> Response:
        if not SavedBiller.objects.filter(user=request.user, id=saved_id).delete()[0]:
            raise NotFound("Not found", code="NOT_FOUND")
        return Response(status=204)
