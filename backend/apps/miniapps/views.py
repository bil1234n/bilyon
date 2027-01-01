from __future__ import annotations

import uuid

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u_decode
from apps.core.errors import BilyonError, NotFound
from apps.core.stepup import require_step_up
from apps.miniapps import services
from apps.miniapps.models import MiniAppIntent


def intent_out(i: MiniAppIntent, with_app: bool = False) -> dict[str, object]:
    return {"id": str(i.id), "app_id": str(i.app_id), "app_name": i.app.name if with_app else None,
            "external_ref": i.external_ref, "amount": i.amount, "currency": i.currency, "memo": i.memo,
            "status": i.status, "expires_at": i.expires_at.isoformat()}


class RegisterAppSerializer(serializers.Serializer):
    name = serializers.CharField(min_length=1, max_length=80)
    public_key = serializers.CharField()
    scopes = serializers.ListField(child=serializers.CharField(), default=["profile.handle", "payments.request"])


class IntentSerializer(serializers.Serializer):
    external_ref = serializers.CharField(min_length=1, max_length=64)
    amount = serializers.IntegerField(min_value=1)
    currency = serializers.CharField(max_length=3)
    memo = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")
    expires_at = serializers.IntegerField()
    signature = serializers.CharField()


class MiniAppsView(APIView):
    @extend_schema(request=RegisterAppSerializer, summary="Register a mini-app (you become the merchant owner)")
    def post(self, request: Request) -> Response:
        s = RegisterAppSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        try:
            app = services.register_app(request.user, d["name"], b64u_decode(d["public_key"]), d["scopes"])
        except (cose.CoseError, ValueError) as exc:
            raise BilyonError(str(exc), code="BAD_PUBLIC_KEY") from exc
        return Response({"id": str(app.id), "name": app.name, "scopes": app.scopes}, status=201)


class CreateIntentView(APIView):
    """Called by the mini-app's own backend; authenticated by its ES256 signature, not a user session."""

    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(request=IntentSerializer, summary="Create a signed payment intent (server-to-server)")
    def post(self, request: Request, app_id: uuid.UUID) -> Response:
        s = IntentSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        i = services.create_intent(app_id, **s.validated_data)
        return Response(intent_out(i), status=201)


class IntentDetailView(APIView):
    @extend_schema(summary="The server's copy of an intent, shown to the user before approval")
    def get(self, request: Request, intent_id: uuid.UUID) -> Response:
        i = MiniAppIntent.objects.select_related("app").filter(id=intent_id).first()
        if i is None:
            raise NotFound("Intent not found", code="MINIAPP_INTENT_NOT_FOUND")
        return Response(intent_out(i, with_app=True))


class ApproveIntentView(APIView):
    @extend_schema(request=None, summary="Approve and pay an intent (always confirmed)")
    def post(self, request: Request, intent_id: uuid.UUID) -> Response:
        i = MiniAppIntent.objects.filter(id=intent_id).first()
        if i is None:
            raise NotFound("Intent not found", code="MINIAPP_INTENT_NOT_FOUND")
        if i.status == MiniAppIntent.Status.PENDING:
            require_step_up(request.user, i.amount, {"type": "miniapp", "intent_id": str(i.id), "amount": i.amount,
                                                     "currency": i.currency},
                            request.headers.get("X-Step-Up-Token"), force=True)
        return Response(intent_out(services.approve_intent(request.user, intent_id)))
