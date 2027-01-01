from __future__ import annotations

import uuid

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.idempotency import idempotency_key, run_idempotent
from apps.split import bills, services


class ShakeSerializer(serializers.Serializer):
    client_ts_ms = serializers.IntegerField()
    clock_offset_ms = serializers.IntegerField(default=0)
    lat = serializers.FloatField(required=False, allow_null=True)
    lon = serializers.FloatField(required=False, allow_null=True)
    geohash = serializers.CharField(max_length=12, required=False, allow_null=True, allow_blank=True)
    total_amount = serializers.IntegerField(required=False, allow_null=True)
    currency = serializers.CharField(max_length=3, required=False, allow_null=True)


class ShakeView(APIView):
    @extend_schema(request=ShakeSerializer, summary="Report a shake (bill holder includes total_amount)")
    def post(self, request: Request) -> Response:
        s = ShakeSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        g = services.record_shake(request.user, client_ts_ms=d["client_ts_ms"], clock_offset_ms=d["clock_offset_ms"],
                                  lat=d.get("lat"), lon=d.get("lon"), geohash=d.get("geohash") or None,
                                  total_amount=d.get("total_amount"), currency=d.get("currency"))
        return Response({"group_id": str(g.id), "closes_at_ms": g.closes_at_ms, "geohash": g.geohash}, status=201)


class GroupView(APIView):
    @extend_schema(summary="Split group (finalised automatically once the window has closed)")
    def get(self, request: Request, group_id: uuid.UUID) -> Response:
        return Response(services.view_group(group_id, request.user))


class PayShareView(APIView):
    @extend_schema(request=None, summary="Pay my share to the bill holder (idempotent)")
    def post(self, request: Request, group_id: uuid.UUID) -> Response:
        m = services.pay_share(group_id, request.user, request.headers.get("X-Step-Up-Token"))
        return Response({"paid": True, "amount": m.share_amount, "entry_id": str(m.paid_entry_id)})


class SharePersonSerializer(serializers.Serializer):
    handle = serializers.CharField(max_length=40)
    amount = serializers.IntegerField(min_value=1, required=False, allow_null=True,
                                      help_text="Leave out for an equal part of whatever is left")


class BillSerializer(serializers.Serializer):
    total_amount = serializers.IntegerField(min_value=2)
    currency = serializers.CharField(max_length=3)
    memo = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")
    include_me = serializers.BooleanField(default=True, help_text="False when the bill wasn't yours at all")
    people = SharePersonSerializer(many=True)


class BillsView(APIView):
    @extend_schema(request=BillSerializer, summary="Split a bill: ask each person for their share (Idempotency-Key)")
    def post(self, request: Request) -> Response:
        s = BillSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data

        def run() -> dict[str, object]:
            return bills.out(bills.create(request.user, d["total_amount"], d["currency"], d["memo"], d["people"],
                                          d["include_me"]))

        code, body = run_idempotent(request.user, "split_bill", idempotency_key(request), d, run, 201)
        return Response(body, status=code)

    @extend_schema(summary="Bills I split, newest first", operation_id="split_bills_list")
    def get(self, request: Request) -> Response:
        return Response({"items": bills.listing(request.user)})


class BillView(APIView):
    @extend_schema(summary="Who has paid their share", operation_id="split_bills_get")
    def get(self, request: Request, bill_id: uuid.UUID) -> Response:
        return Response(bills.view(request.user, bill_id))


class RemindView(APIView):
    @extend_schema(request=None, summary="Remind everybody who hasn't paid (once every 6 hours)")
    def post(self, request: Request, bill_id: uuid.UUID) -> Response:
        return Response(bills.remind(request.user, bill_id))
