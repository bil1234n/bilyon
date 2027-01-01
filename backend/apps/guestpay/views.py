from __future__ import annotations

import uuid

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import BilyonError, NotFound
from apps.core.stepup import require_step_up
from apps.guestpay import identity, services
from apps.guestpay.models import IdentityCheck
from apps.merchants import services as merchants
from apps.merchants import team
from apps.merchants.models import Merchant


class TurnOnSerializer(serializers.Serializer):
    pin = serializers.CharField(max_length=6, help_text="A separate PIN, only for paying on other phones")
    per_payment = serializers.IntegerField(min_value=1)
    per_day = serializers.IntegerField(min_value=1)


class GuestStartSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=24, help_text="The customer's own number")
    amount = serializers.IntegerField(min_value=1)
    currency = serializers.CharField(max_length=3, default="ETB")
    title = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    till = serializers.CharField(
        max_length=6,
        required=False,
        allow_blank=True,
        default="",
        help_text="Pay this business. Leave out to use the business whose till you run",
    )
    business = serializers.UUIDField(required=False, allow_null=True, default=None)


class ConfirmSerializer(serializers.Serializer):
    sealed = serializers.CharField(
        max_length=600, help_text="{pin, code} encrypted to seal_key (apps/guestpay/seal.py)"
    )


class SimulatedSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=60, help_text="Sandbox only: whose face this is")


class GuestPaySettingsView(APIView):
    @extend_schema(summary="Paying on another phone: my settings and recent payments")
    def get(self, request: Request) -> Response:
        return Response({**services.settings_out(request.user), "recent": services.recent(request.user)})

    @extend_schema(request=TurnOnSerializer, summary="Turn it on, with its own PIN and limits (always confirmed)")
    def post(self, request: Request) -> Response:
        s = TurnOnSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        require_step_up(
            request.user,
            0,
            {"type": "guest_pay", "per_payment": d["per_payment"], "per_day": d["per_day"]},
            request.headers.get("X-Step-Up-Token"),
            force=True,
        )
        services.turn_on(request.user, d["pin"], d["per_payment"], d["per_day"], request)
        return Response(services.settings_out(request.user))

    @extend_schema(request=None, summary="Turn it off")
    def delete(self, request: Request) -> Response:
        services.turn_off(request.user, request)
        return Response(services.settings_out(request.user))


class LinkFaceView(APIView):
    @extend_schema(request=None, summary="Link my face or fingerprint through the ID service (always confirmed)")
    def post(self, request: Request) -> Response:
        require_step_up(request.user, 0, {"type": "guest_face"}, request.headers.get("X-Step-Up-Token"), force=True)
        if not services.settings_out(request.user)["enabled"]:
            raise BilyonError("Turn this on first", code="GUEST_PAY_OFF")
        return Response(services.begin_identity(IdentityCheck.Purpose.LINK, user=request.user))


class NotMeView(APIView):
    @extend_schema(request=None, summary="That wasn't me: switch it off and claim the money back")
    def post(self, request: Request, guest_id: uuid.UUID) -> Response:
        return Response(services.not_me(request.user, guest_id, request))


class StartView(APIView):
    @extend_schema(request=GuestStartSerializer, summary="A customer wants to pay with this phone")
    def post(self, request: Request) -> Response:
        s = GuestStartSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if d["business"]:
            m = Merchant.objects.filter(id=d["business"]).first()
            if m is None or not team.can(team.role_of(request.user, m), "accept"):
                raise NotFound("You don't work at that business", code="BUSINESS_NOT_FOUND")
        else:
            m = merchants.lookup(d["till"]) if d["till"] else merchants.merchant_of(request.user)
        return Response(
            services.start(request.user, request, m, d["amount"], d["currency"].upper(), d["phone"], d["title"]),
            status=201,
        )


class GuestView(APIView):
    @extend_schema(summary="Where this payment stands (poll while the face check runs in the browser)")
    def get(self, request: Request, guest_id: uuid.UUID) -> Response:
        return Response(services.out(services._live(guest_id, request.user)))  # noqa: SLF001


class CodeView(APIView):
    @extend_schema(request=None, summary="Text a code to the customer's number")
    def post(self, request: Request, guest_id: uuid.UUID) -> Response:
        return Response(services.send_code(request.user, guest_id))


class FaceView(APIView):
    @extend_schema(request=None, summary="Start the face / fingerprint check")
    def post(self, request: Request, guest_id: uuid.UUID) -> Response:
        return Response(services.begin_face(request.user, guest_id))


class ConfirmView(APIView):
    @extend_schema(request=ConfirmSerializer, summary="PIN (and code) from the customer, encrypted: pay")
    def post(self, request: Request, guest_id: uuid.UUID) -> Response:
        s = ConfirmSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return Response(services.out(services.confirm(request.user, guest_id, s.validated_data["sealed"])))


class SimulatedCheckView(APIView):
    @extend_schema(request=SimulatedSerializer, summary="Sandbox: finish a simulated face check")
    def post(self, request: Request, check_id: uuid.UUID) -> Response:
        p = identity.provider()
        if p is None or p.name != "sandbox":
            raise NotFound("Not available", code="NOT_FOUND")
        s = SimulatedSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        services.finish_identity(check_id, s.validated_data["subject"])
        return Response({"done": True})  # not whether it matched: the till must not learn that


@require_GET
def identity_return(request: HttpRequest) -> HttpResponse:
    """The ID service sends the browser back here. The page says only that the check is finished."""
    ok = False
    try:
        check_id = services.check_from_state(request.GET.get("state", ""))
        if request.GET.get("code"):
            services.finish_identity(check_id, request.GET["code"][:2000])
            ok = True
    except BilyonError:
        ok = False
    return render(request, "guestpay/returned.html", {"ok": ok}, status=200 if ok else 400)
