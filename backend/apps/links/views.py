from __future__ import annotations

import uuid

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.phone import normalize_phone
from apps.core.errors import NotFound
from apps.core.idempotency import idempotency_key, run_idempotent
from apps.core.stepup import require_step_up
from apps.links import services
from apps.links.models import PaymentLink


def link_out(link: PaymentLink, with_creator: bool = False) -> dict[str, object]:
    out: dict[str, object] = {"id": str(link.id), "amount": link.amount, "currency": link.currency,
                              "memo": link.memo, "status": link.status.lower(),
                              "expires_at": link.expires_at.isoformat(), "for_phone": bool(link.to_phone)}
    if with_creator:
        out["creator"] = {"handle": link.creator.handle, "display_name": link.creator.display_name}
    return out


class CreateLinkSerializer(serializers.Serializer):
    amount = serializers.IntegerField(min_value=1)
    currency = serializers.CharField(max_length=3)
    ttl_seconds = serializers.IntegerField(default=3600)
    memo = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")
    to_phone = serializers.CharField(max_length=24, required=False, allow_blank=True, default="",
                                     help_text="Send it by SMS to this number; only its owner can take it")


class ClaimSerializer(serializers.Serializer):
    secret = serializers.CharField(max_length=100)


def _strip_secret(resp: dict[str, object]) -> dict[str, object]:
    """The secret exists only in the first response; replays get the link without its URL."""
    return {k: v for k, v in resp.items() if k not in ("url", "app_url")} | {"secret_redacted": True}


class LinksView(APIView):
    @extend_schema(request=CreateLinkSerializer, summary="Create a self-destructing payment link (escrows funds)")
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        s = CreateLinkSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        # Escrowing money behind a bearer link is a payment: same PIN / biometric policy as a transfer.
        intent = {"type": "link", "amount": d["amount"], "currency": str(d["currency"]).upper(), "idempotency_key": key}
        if d["to_phone"]:
            intent["to_phone"] = normalize_phone(d["to_phone"])
        require_step_up(request.user, d["amount"], intent, request.headers.get("X-Step-Up-Token"))

        def run() -> dict[str, object]:
            link, secret = services.create_link(request.user, d["amount"], d["currency"], d["ttl_seconds"],
                                                d["memo"], key, d["to_phone"])
            # The person sending doesn't get the secret when it went to somebody's phone.
            return {**link_out(link), **({} if link.to_phone else services.link_urls(link, secret))}

        _, out = run_idempotent(request.user, "link", key, dict(d), run, 201, redact=_strip_secret)
        return Response(out, status=201)


class LinkDetailView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(summary="Public link preview (amount, memo, status, creator)")
    def get(self, request: Request, link_id: uuid.UUID) -> Response:
        link = PaymentLink.objects.select_related("creator").filter(id=link_id).first()
        if link is None:
            raise NotFound("Link not found", code="LINK_NOT_FOUND")
        return Response(link_out(link, with_creator=True))


class ClaimLinkView(APIView):
    @extend_schema(request=ClaimSerializer, summary="Claim a link with the secret from its URL fragment")
    def post(self, request: Request, link_id: uuid.UUID) -> Response:
        s = ClaimSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return Response(link_out(services.claim(request.user, link_id, s.validated_data["secret"])))


class CancelLinkView(APIView):
    @extend_schema(request=None, summary="Cancel my link and refund the escrow")
    def post(self, request: Request, link_id: uuid.UUID) -> Response:
        return Response(link_out(services.cancel(request.user, link_id)))


class PeekLinkView(APIView):
    """The web page behind a money link. The secret arrives in the body, so it's never part of a logged address."""

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_scope = "auth"

    @extend_schema(request=ClaimSerializer, summary="Money link page: who sent it and how much", operation_id="public_link_peek")
    def post(self, request: Request, link_id: uuid.UUID) -> Response:
        s = ClaimSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        link = services.peek(link_id, s.validated_data["secret"])
        return Response({"from": link.creator.display_name, "amount": link.amount, "currency": link.currency,
                         "memo": link.memo, "expires_at": link.expires_at.isoformat()})
