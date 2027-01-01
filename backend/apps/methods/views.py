"""The checkout page's ways to pay, the pages customers pass through, and the address providers call back."""
from __future__ import annotations

import json
import uuid
from typing import Any
from urllib.parse import urlsplit

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.security import client_ip
from apps.core.errors import NotFound
from apps.core.idempotency import idempotency_key
from apps.core.pagetext import EN
from apps.core.throttle import hit
from apps.methods import catalog, services, topups
from apps.methods.models import PaymentAttempt


class PayWithSerializer(serializers.Serializer):
    method = serializers.ChoiceField(choices=list(catalog.METHODS))
    phone_number = serializers.CharField(max_length=24, required=False, allow_blank=True, default="")


class PayWithView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_scope = "auth"

    @extend_schema(request=PayWithSerializer, summary="Checkout page: pay with telebirr, M-PESA or a card",
                   operation_id="public_checkout_pay_with")
    def post(self, request: Request, payment_id: uuid.UUID) -> Response:
        s = PayWithSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if d["phone_number"]:  # so nobody can pester a stranger's phone through us
            hit(f"mpesa:{d['phone_number'][-9:]}", 6, 3600, "That number got a lot of requests. Try again in an hour.")
        a = services.start(payment_id, d["method"], d["phone_number"])
        return Response({"attempt": services.out(a)}, status=201)


class TopUpSerializer(serializers.Serializer):
    method = serializers.ChoiceField(choices=list(catalog.METHODS))
    amount = serializers.IntegerField(min_value=1, help_text="Santim that should reach the wallet; a fee comes on top")
    phone_number = serializers.CharField(max_length=24, required=False, allow_blank=True, default="",
                                         help_text="M-PESA: whose phone to ask. Your own number if left out")


class TopUpsView(APIView):
    throttle_scope = "auth"

    @extend_schema(summary="Ways to add money to my wallet, and my latest top-ups", operation_id="top_ups")
    def get(self, request: Request) -> Response:
        return Response(topups.overview(request.user))

    @extend_schema(request=TopUpSerializer, summary="Add money from telebirr, M-PESA or a card (Idempotency-Key)",
                   operation_id="top_up_create")
    def post(self, request: Request) -> Response:
        s = TopUpSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        a = topups.start(request.user, d["method"], d["amount"], d["phone_number"], idempotency_key(request))
        return Response(topups.out(a), status=201)


class TopUpView(APIView):
    @extend_schema(summary="How is my top-up going?", operation_id="top_up")
    def get(self, request: Request, attempt_id: uuid.UUID) -> Response:
        if not PaymentAttempt.objects.filter(id=attempt_id, user=request.user).exists():
            raise NotFound("Top-up not found", code="TOP_UP_NOT_FOUND")
        return Response(topups.out(services.check(attempt_id)))


@require_GET
def come_back(request: HttpRequest, attempt_id: uuid.UUID) -> HttpResponse:
    """Where telebirr or the bank sends the customer afterwards."""
    try:
        a = services.check(attempt_id, now=True)
    except NotFound:
        return redirect("/")
    return redirect(f"/checkout/{a.payment_id}" if a.payment_id else f"/pay/done/{a.id}")


@require_GET
def done_page(request: HttpRequest, attempt_id: uuid.UUID) -> HttpResponse:
    """Where people land after adding money. The app already knows; this only says so and points back to it."""
    a = PaymentAttempt.objects.filter(id=attempt_id, payment=None).first()
    if a is None:
        return redirect("/")
    if a.status == "WAITING":
        a = services.check(a.id)
    return render(request, "pay/done.html", {"a": a, "added": a.amount - a.fee, "method": catalog.METHODS[a.method], "t": EN})


@csrf_exempt
@require_POST
def callback(request: HttpRequest, attempt_id: uuid.UUID, token: str) -> HttpResponse:
    try:
        body: Any = json.loads(request.body[:65536] or b"{}")
    except ValueError:
        body = {}
    try:
        services.callback(attempt_id, token, body if isinstance(body, dict) else {})
    except NotFound:
        return JsonResponse({"error": "not found"}, status=404)
    return JsonResponse({"code": "0", "msg": "success", "ResultCode": 0, "ResultDesc": "Success"})


@require_GET
def card_page(request: HttpRequest, attempt_id: uuid.UUID) -> HttpResponse:
    """Opens the bank's card page. Its script is the only foreign script on this site, and only this page may load it."""
    a = PaymentAttempt.objects.select_related("payment__merchant").filter(
        id=attempt_id, method="card", connector="live", status="WAITING").first()
    if a is None or not a.state.get("session"):
        return redirect("/")
    host = "{0.scheme}://{0.netloc}".format(urlsplit(a.state["script"]))
    resp = render(request, "pay/card.html", {
        "a": a, "session": a.state["session"], "script": a.state["script"], "t": EN})
    resp["Content-Security-Policy"] = (
        f"default-src 'none'; script-src {host} 'nonce-{request.csp_nonce}'; connect-src {host}; frame-src {host}; "  # type: ignore[attr-defined]
        f"img-src 'self' {host} data:; style-src 'self' 'unsafe-inline'; font-src 'self'; form-action {host}; "
        "base-uri 'none'; frame-ancestors 'none'")
    resp["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    return resp


@require_http_methods(["GET", "POST"])
def sandbox_page(request: HttpRequest, attempt_id: uuid.UUID) -> HttpResponse:
    """Stands in for telebirr's or the bank's page while no real connection is set up."""
    hit(f"sandbox:{client_ip(request)}", 240, 3600)
    a = PaymentAttempt.objects.select_related("payment__merchant").filter(id=attempt_id, connector="sandbox").first()
    if a is None:
        return redirect("/")
    if request.method == "POST":
        services.choose_sandbox_outcome(a.id, request.POST.get("outcome", ""))
        return redirect(f"/pay/return/{a.id}")
    if a.status != "WAITING":
        return redirect(f"/pay/return/{a.id}")
    return render(request, "pay/sandbox.html", {"a": a, "method": catalog.METHODS[a.method],
                                                "t": EN})
