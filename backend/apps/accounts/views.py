from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import security, services, sessions
from apps.accounts.device_fields import DeviceFields, to_info
from apps.accounts.models import AuthChallenge, User
from apps.accounts.phone import trust_device
from apps.core.crypto import tokens
from apps.core.errors import Unauthorized


class RegisterOptionsSerializer(serializers.Serializer):
    handle = serializers.CharField(max_length=40)
    display_name = serializers.CharField(min_length=1, max_length=80)


class VerifySerializer(serializers.Serializer):
    challenge_id = serializers.UUIDField()
    credential = serializers.DictField()


class PhoneVerifySerializer(VerifySerializer):
    """On a phone, a passkey sign-in can enrol the phone at the same time, which binds the session to it."""

    device = DeviceFields(required=False, allow_null=True, default=None)


def _start(user: User, d: dict, request: Request) -> dict:
    dev = trust_device(user, to_info(d["device"]), str(d["challenge_id"]), request) if d.get("device") else None
    out: dict = {"user": user_out(user), "session_token": sessions.start(user, request, "passkey", dev)}
    if dev is not None:
        out["device"] = {"id": str(dev.id), "device_id": dev.device_id, "biometrics": False}
    return out


class LoginOptionsSerializer(serializers.Serializer):
    handle = serializers.CharField(max_length=40, required=False, allow_null=True, allow_blank=True)


class StepUpOptionsSerializer(serializers.Serializer):
    intent = serializers.DictField()


def user_out(u: User) -> dict[str, str]:
    return {"id": str(u.id), "handle": u.handle, "display_name": u.display_name}


class PublicAuthView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_scope = "auth"


class RegisterOptionsView(PublicAuthView):
    @extend_schema(request=RegisterOptionsSerializer, summary="Begin passkey registration")
    def post(self, request: Request) -> Response:
        s = RegisterOptionsSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return Response(services.registration_options(s.validated_data["handle"], s.validated_data["display_name"]))


class RegisterVerifyView(PublicAuthView):
    @extend_schema(request=PhoneVerifySerializer, summary="Finish passkey registration; returns a session token")
    def post(self, request: Request) -> Response:
        s = PhoneVerifySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = services.verify_registration(s.validated_data["challenge_id"], s.validated_data["credential"])
        security.record(user, "REGISTERED", request)
        return Response(_start(user, s.validated_data, request))


class LoginOptionsView(PublicAuthView):
    @extend_schema(request=LoginOptionsSerializer, summary="Begin passkey login")
    def post(self, request: Request) -> Response:
        s = LoginOptionsSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return Response(services.login_options(s.validated_data.get("handle") or None))


class LoginVerifyView(PublicAuthView):
    @extend_schema(request=PhoneVerifySerializer, summary="Finish passkey login; returns a session token")
    def post(self, request: Request) -> Response:
        s = PhoneVerifySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user, _ = services.verify_assertion(s.validated_data["challenge_id"], s.validated_data["credential"],
                                            AuthChallenge.Purpose.LOGIN)
        security.record(user, "LOGIN", request)
        return Response(_start(user, s.validated_data, request))


class StepUpOptionsView(APIView):
    throttle_scope = "auth"

    @extend_schema(request=StepUpOptionsSerializer, summary="Begin an intent-bound biometric step-up")
    def post(self, request: Request) -> Response:
        s = StepUpOptionsSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        ih = tokens.intent_hash(s.validated_data["intent"])
        return Response({**services.step_up_options(request.user, ih), "intent_hash": ih})


class StepUpVerifyView(APIView):
    throttle_scope = "auth"

    @extend_schema(request=VerifySerializer, summary="Finish step-up; returns a short-lived step-up token")
    def post(self, request: Request) -> Response:
        s = VerifySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        asserted, ch = services.verify_assertion(s.validated_data["challenge_id"], s.validated_data["credential"],
                                                 AuthChallenge.Purpose.STEP_UP)
        if asserted.id != request.user.id or not ch.intent_hash:
            raise Unauthorized("Step-up must be performed by the session user", code="STEP_UP_MISMATCH")
        from django.conf import settings

        security.record(asserted, "STEP_UP", request)
        return Response({"step_up_token": tokens.issue_step_up(str(asserted.id), ch.intent_hash, ["passkey"]),
                         "intent_hash": ch.intent_hash, "expires_in": settings.BILYON["STEP_UP_TTL_SECONDS"]})
