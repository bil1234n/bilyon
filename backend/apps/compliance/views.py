"""Customer KYC API: see your level and limits, submit documents to move up a level."""

from __future__ import annotations

import uuid

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.compliance import services
from apps.compliance.models import KycSubmission
from apps.core.errors import NotFound
from apps.merchants.models import Merchant


class KycSubmitSerializer(serializers.Serializer):
    level = serializers.ChoiceField(choices=[1, 2])
    full_name = serializers.CharField(max_length=120)
    date_of_birth = serializers.DateField()
    id_type = serializers.ChoiceField(choices=KycSubmission.IdType.choices)
    id_number = serializers.CharField(max_length=40)
    address = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    document_base64 = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="JPEG/PNG photo of the ID, base64 (level 2, max 2 MB)"
    )


class KycView(APIView):
    throttle_scope = "auth"

    @extend_schema(summary="My verification level, limits and pending review", operation_id="kyc_status")
    def get(self, request: Request) -> Response:
        return Response(services.kyc_status(request.user))

    @extend_schema(request=KycSubmitSerializer, summary="Submit ID to raise my level", operation_id="kyc_submit")
    def post(self, request: Request) -> Response:
        s = KycSubmitSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        services.submit_kyc(request.user, request=request, **s.validated_data)
        return Response(services.kyc_status(request.user), status=201)


class BusinessCheckSerializer(serializers.Serializer):
    legal_name = serializers.CharField(max_length=120, help_text="As printed on the trade licence")
    tax_id = serializers.CharField(max_length=20, help_text="TIN, 10 digits")
    licence_number = serializers.CharField(max_length=60)
    document_base64 = serializers.CharField(help_text="JPEG/PNG photo of the licence, base64, max 2 MB")


class BusinessCheckView(APIView):
    throttle_scope = "auth"

    def _mine(self, request: Request, business_id: uuid.UUID) -> Merchant:
        m = Merchant.objects.filter(id=business_id, owner=request.user).first()
        if m is None:
            raise NotFound("Business not found", code="MERCHANT_NOT_FOUND")
        return m

    @extend_schema(summary="Has my business been checked?", operation_id="business_check")
    def get(self, request: Request, business_id: uuid.UUID) -> Response:
        return Response(services.business_check_out(self._mine(request, business_id)))

    @extend_schema(request=BusinessCheckSerializer, summary="Send my trade licence to get the green tick",
                   operation_id="business_check_submit")
    def post(self, request: Request, business_id: uuid.UUID) -> Response:
        m = self._mine(request, business_id)
        s = BusinessCheckSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        services.submit_business(request.user, m, request=request, **s.validated_data)
        return Response(services.business_check_out(m), status=201)
