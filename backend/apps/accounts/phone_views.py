"""HTTP API for phone + PIN sign-in, PIN management, trusted devices and sessions."""
from __future__ import annotations

import uuid

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import phone, security, sessions, weblogin
from apps.accounts.device_fields import DeviceFields
from apps.accounts.device_fields import to_info as _device
from apps.accounts.models import AuthSession, OtpChallenge, TrustedDevice
from apps.accounts.views import PublicAuthView
from apps.core.authentication import TICKET_TTL, issue_socket_ticket
from apps.core.errors import NotFound
from apps.core.stepup import require_step_up


class StartSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=24)
    purpose = serializers.ChoiceField(choices=["sign_in", "reset_pin"], default="sign_in")


class OtpVerifySerializer(serializers.Serializer):
    otp_id = serializers.UUIDField()
    code = serializers.CharField(max_length=6, min_length=6)


class RegisterSerializer(DeviceFields):
    ticket = serializers.CharField()
    handle = serializers.CharField(max_length=40)
    display_name = serializers.CharField(min_length=1, max_length=80)
    pin = serializers.CharField(max_length=6)


class EnrollSerializer(DeviceFields):
    ticket = serializers.CharField()
    pin = serializers.CharField(max_length=6)


class ResetSerializer(DeviceFields):
    ticket = serializers.CharField()
    new_pin = serializers.CharField(max_length=6)


class KnownPhoneSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=24)
    device_id = serializers.CharField(max_length=64)


class PinLoginSerializer(KnownPhoneSerializer):
    pin = serializers.CharField(max_length=6)
    signals = serializers.DictField(required=False, default=dict)


class BioLoginSerializer(KnownPhoneSerializer):
    signature = serializers.CharField(max_length=128)


class BioKeySerializer(serializers.Serializer):
    public_key = serializers.CharField(max_length=128)
    proof = serializers.CharField(max_length=128)


class BioStepUpSerializer(serializers.Serializer):
    intent = serializers.DictField()
    ts = serializers.IntegerField()
    signature = serializers.CharField(max_length=128)
    prior = serializers.CharField(required=False, allow_blank=True, allow_null=True, default=None)


class ChangePinSerializer(serializers.Serializer):
    old_pin = serializers.CharField(max_length=6)
    new_pin = serializers.CharField(max_length=6)


class PinStepUpSerializer(serializers.Serializer):
    intent = serializers.DictField()
    pin = serializers.CharField(max_length=6)
    prior = serializers.CharField(required=False, allow_blank=True, allow_null=True, default=None,
                                  help_text="A fingerprint/face grant for the same intent (large payments)")


class LinkPhoneStartSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=24)


def _valid(cls: type[serializers.Serializer], request: Request) -> dict:
    s = cls(data=request.data)
    s.is_valid(raise_exception=True)
    return dict(s.validated_data)


class PhoneStartView(PublicAuthView):
    @extend_schema(request=StartSerializer, summary="Step 1: send a 6-digit SMS code to a phone number")
    def post(self, request: Request) -> Response:
        d = _valid(StartSerializer, request)
        return Response(phone.start_otp(d["phone"], d["purpose"], request))


class PhoneVerifyView(PublicAuthView):
    @extend_schema(request=OtpVerifySerializer, summary="Step 2: check the SMS code; returns a one-time ticket")
    def post(self, request: Request) -> Response:
        d = _valid(OtpVerifySerializer, request)
        return Response(phone.verify_otp(d["otp_id"], d["code"]))


class PhoneRegisterView(PublicAuthView):
    @extend_schema(request=RegisterSerializer, summary="Step 3 (new number): create the account and PIN")
    def post(self, request: Request) -> Response:
        d = _valid(RegisterSerializer, request)
        return Response(phone.register(d["ticket"], d["handle"], d["display_name"], d["pin"], _device(d), request),
                        status=201)


class PhoneEnrollView(PublicAuthView):
    @extend_schema(request=EnrollSerializer, summary="Step 3 (known number, new phone): trust this device with PIN")
    def post(self, request: Request) -> Response:
        d = _valid(EnrollSerializer, request)
        return Response(phone.enroll_device(d["ticket"], d["pin"], _device(d), request))


class PinLoginView(PublicAuthView):
    @extend_schema(request=PinLoginSerializer, summary="Sign in with the PIN (request signed by a trusted phone)")
    def post(self, request: Request) -> Response:
        d = _valid(PinLoginSerializer, request)
        return Response(phone.pin_login(d["phone"], d["device_id"], d["pin"], request, d["signals"]))


class BioLoginView(PublicAuthView):
    @extend_schema(request=BioLoginSerializer, summary="Sign in with fingerprint or face on a trusted phone")
    def post(self, request: Request) -> Response:
        d = _valid(BioLoginSerializer, request)
        return Response(phone.bio_login(d["phone"], d["device_id"], d["signature"], request))


class DeviceStatusView(PublicAuthView):
    @extend_schema(request=KnownPhoneSerializer,
                   summary="Before sign-in: was the PIN reset or a phone added that this phone doesn't know about?")
    def post(self, request: Request) -> Response:
        d = _valid(KnownPhoneSerializer, request)
        return Response(phone.device_status(d["phone"], d["device_id"], request))


class DeviceFreezeView(PublicAuthView):
    @extend_schema(request=KnownPhoneSerializer, summary="That wasn't me: freeze the account from a trusted phone")
    def post(self, request: Request) -> Response:
        d = _valid(KnownPhoneSerializer, request)
        phone.freeze_from_device(d["phone"], d["device_id"], request)
        return Response({"frozen": True})


class FreezeView(APIView):
    @extend_schema(request=None, summary="Freeze my account: no money leaves, every session ends")
    def post(self, request: Request) -> Response:
        s = sessions.current(request)
        phone.freeze(request.user, s.device if s else None, request)
        return Response({"frozen": True})


class UnfreezeView(APIView):
    throttle_scope = "auth"

    @extend_schema(request=None, summary="Unfreeze (same phone, confirmed with PIN or biometrics)")
    def post(self, request: Request) -> Response:
        require_step_up(request.user, 0, {"type": "unfreeze"}, request.headers.get("X-Step-Up-Token"), force=True)
        phone.unfreeze(request.user, request)
        return Response({"frozen": False})


class BiometricsView(APIView):
    throttle_scope = "auth"

    @extend_schema(request=BioKeySerializer, summary="Turn on fingerprint / face for this phone")
    def post(self, request: Request) -> Response:
        d = _valid(BioKeySerializer, request)
        require_step_up(request.user, 0, {"type": "enable_biometrics", "public_key": d["public_key"]},
                        request.headers.get("X-Step-Up-Token"), force=True)
        return Response(phone.device_out(phone.enable_biometrics(request.user, d["public_key"], d["proof"], request)))

    @extend_schema(request=None, summary="Turn off fingerprint / face for this phone")
    def delete(self, request: Request) -> Response:
        return Response(phone.device_out(phone.disable_biometrics(request.user, request)))


class BioStepUpView(APIView):
    throttle_scope = "auth"

    @extend_schema(request=BioStepUpSerializer, summary="Confirm one exact action with fingerprint or face")
    def post(self, request: Request) -> Response:
        d = _valid(BioStepUpSerializer, request)
        return Response(phone.bio_step_up(request.user, d["intent"], d["ts"], d["signature"], request, d["prior"]))


class SocketTicketView(APIView):
    @extend_schema(request=None, summary="One-time ticket (30 s) for opening a WebSocket")
    def post(self, request: Request) -> Response:
        s = sessions.current(request)
        return Response({"ticket": issue_socket_ticket(s), "expires_in": TICKET_TTL})


class PinResetView(PublicAuthView):
    @extend_schema(request=ResetSerializer, summary="Forgot PIN: set a new one after SMS verification")
    def post(self, request: Request) -> Response:
        d = _valid(ResetSerializer, request)
        return Response(phone.reset_pin(d["ticket"], d["new_pin"], _device(d), request))


class ChangePinView(APIView):
    throttle_scope = "auth"

    @extend_schema(request=ChangePinSerializer, summary="Change my PIN")
    def post(self, request: Request) -> Response:
        d = _valid(ChangePinSerializer, request)
        phone.change_pin(request.user, d["old_pin"], d["new_pin"], request)
        return Response({"status": "changed"})


class PinStepUpView(APIView):
    throttle_scope = "auth"

    @extend_schema(request=PinStepUpSerializer, summary="Confirm one payment intent with my PIN")
    def post(self, request: Request) -> Response:
        d = _valid(PinStepUpSerializer, request)
        return Response(phone.pin_step_up(request.user, d["intent"], d["pin"], request, d["prior"]))


class LinkPhoneStartView(APIView):
    throttle_scope = "auth"

    @extend_schema(request=LinkPhoneStartSerializer, summary="Add a phone number to my account: send SMS code")
    def post(self, request: Request) -> Response:
        d = _valid(LinkPhoneStartSerializer, request)
        return Response(phone.start_otp(d["phone"], OtpChallenge.Purpose.LINK_PHONE, request))


class LinkPhoneSerializer(EnrollSerializer):
    pass


class LinkPhoneView(APIView):
    throttle_scope = "auth"

    @extend_schema(request=LinkPhoneSerializer, summary="Add a phone number + PIN to my account")
    def post(self, request: Request) -> Response:
        d = _valid(LinkPhoneSerializer, request)
        return Response(phone.link_phone(request.user, d["ticket"], d["pin"], _device(d), request))


class LogoutView(APIView):
    @extend_schema(request=None, summary="Sign out this session (?everywhere=true signs out all others too)")
    def post(self, request: Request) -> Response:
        sid = sessions.current_sid(request)
        everywhere = str(request.query_params.get("everywhere", "")).lower() in {"1", "true", "yes"}
        n = sessions.revoke(request.user.id, everything=True) if everywhere else sessions.revoke(request.user.id,
                                                                                                  sid=sid)
        security.record(request.user, "SESSION_REVOKED", request, count=n, everywhere=everywhere)
        return Response({"revoked": n})


class SessionsView(APIView):
    @extend_schema(summary="My active sessions")
    def get(self, request: Request) -> Response:
        sid = sessions.current_sid(request)
        rows = (AuthSession.objects.filter(user=request.user, revoked_at__isnull=True)
                .select_related("device").order_by("-created_at")[:50])
        from django.utils import timezone

        now = timezone.now()
        return Response({"items": [sessions.out(s, sid) for s in rows if s.expires_at > now]})


class SessionDetailView(APIView):
    @extend_schema(request=None, summary="Sign out one of my sessions")
    def delete(self, request: Request, session_id: uuid.UUID) -> Response:
        if not sessions.revoke(request.user.id, sid=session_id):
            raise NotFound("Session not found", code="SESSION_NOT_FOUND")
        security.record(request.user, "SESSION_REVOKED", request, count=1)
        return Response(status=204)


class TrustedDevicesView(APIView):
    @extend_schema(summary="Phones trusted for PIN sign-in")
    def get(self, request: Request) -> Response:
        rows = TrustedDevice.objects.filter(user=request.user, revoked_at__isnull=True).order_by("-last_used_at")
        mine = AuthSession.objects.filter(id=sessions.current_sid(request)).values_list("device_id", flat=True).first()
        return Response({"items": [{**phone.device_out(d), "current": d.id == mine} for d in rows]})


class TrustedDeviceDetailView(APIView):
    @extend_schema(request=None, summary="Stop trusting a phone (signs it out)")
    def delete(self, request: Request, device_pk: uuid.UUID) -> Response:
        dev = TrustedDevice.objects.filter(id=device_pk, user=request.user, revoked_at__isnull=True).first()
        if dev is None:
            raise NotFound("Device not found", code="DEVICE_NOT_FOUND")
        phone.untrust(request.user, dev, request)
        return Response(status=204)


class WebLoginAnswerSerializer(serializers.Serializer):
    approve = serializers.BooleanField()
    number = serializers.IntegerField(required=False, allow_null=True, default=None)


class WebLoginView(APIView):
    throttle_scope = "auth"

    @extend_schema(summary="A browser wants to sign in: which one, from where, and the numbers to choose from")
    def get(self, request: Request, login_id: uuid.UUID) -> Response:
        return Response(weblogin.describe(login_id))

    @extend_schema(request=WebLoginAnswerSerializer, summary="Approve (step-up) or refuse a browser sign-in")
    def post(self, request: Request, login_id: uuid.UUID) -> Response:
        d = _valid(WebLoginAnswerSerializer, request)
        if d["approve"]:
            require_step_up(request.user, 0, {"type": "web_login", "login_id": str(login_id), "number": d["number"]},
                            request.headers.get("X-Step-Up-Token"), force=True)
        weblogin.answer(request.user, login_id, d["number"], d["approve"], request)
        return Response({"approved": d["approve"]})
