"""Signed-in user's account management: profile, passkeys, security timeline, limits, recent contacts."""
from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import security
from apps.accounts.models import SecurityEvent, User, WebAuthnCredential
from apps.core.crypto.tokens import b64u
from apps.core.currency import validate_currency
from apps.core.errors import Conflict, NotFound
from apps.risk.services import summary as limits_summary


class PasskeysView(APIView):
    @extend_schema(summary="My registered passkeys")
    def get(self, request: Request) -> Response:
        rows = WebAuthnCredential.objects.filter(user=request.user).order_by("created_at")
        return Response({"items": [{
            "id": str(c.id), "credential_id": b64u(bytes(c.credential_id)), "aaguid": c.aaguid,
            "backed_up": c.backed_up, "created_at": c.created_at.isoformat(),
            "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None} for c in rows]})


class PasskeyDetailView(APIView):
    @extend_schema(request=None, summary="Remove a passkey (the last one cannot be removed)")
    def delete(self, request: Request, passkey_id: str) -> Response:
        with transaction.atomic():
            creds = list(WebAuthnCredential.objects.select_for_update().filter(user=request.user))
            target = next((c for c in creds if str(c.id) == passkey_id), None)
            if target is None:
                raise NotFound("Passkey not found", code="PASSKEY_NOT_FOUND")
            if len(creds) == 1 and not (request.user.phone and request.user.pin_hash):
                raise Conflict("You cannot remove your only passkey", code="LAST_PASSKEY")
            target.delete()
            security.record(request.user, "PASSKEY_REMOVED", request, passkey_id=passkey_id)
        return Response(status=204)


class SecurityEventsView(APIView):
    @extend_schema(summary="My security activity (sign-ins, step-ups, device changes)")
    def get(self, request: Request) -> Response:
        rows = SecurityEvent.objects.filter(user=request.user)[:100]
        return Response({"items": [security.out(e) for e in rows]})


class LimitsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("currency", str, default="ETB")],
                   summary="My spending limits and current usage")
    def get(self, request: Request) -> Response:
        currency = validate_currency(request.query_params.get("currency") or settings.BILYON["HOME_CURRENCY"])
        return Response(limits_summary(request.user.id, currency))


class RecentContactsView(APIView):
    """Only people I dealt with as a person. A shop's customers don't get to see who owns it, nor the owner who they are."""

    @extend_schema(summary="People I recently paid or was paid by")
    def get(self, request: Request) -> Response:
        from apps.ledger.history import BETWEEN_PEOPLE
        from apps.ledger.models import AccountKind, Posting

        personal = Posting.objects.filter(entry__kind__in=BETWEEN_PEOPLE,
                                          account__kind__in=(AccountKind.USER_WALLET, AccountKind.OFFLINE_RESERVE))
        my_entries = personal.filter(account__owner=request.user).values("entry_id")
        rows = (personal.filter(entry_id__in=my_entries, account__owner__isnull=False)
                .exclude(account__owner=request.user)
                .values("account__owner").annotate(last=Max("entry__created_at")).order_by("-last")[:12])
        users = {u.id: u for u in User.objects.filter(id__in=[r["account__owner"] for r in rows])}
        return Response({"items": [{
            "user_id": str(r["account__owner"]), "handle": users[r["account__owner"]].handle,
            "display_name": users[r["account__owner"]].display_name, "last_interaction": r["last"].isoformat()}
            for r in rows if r["account__owner"] in users]})


class ProfileSerializer(serializers.Serializer):
    display_name = serializers.CharField(min_length=1, max_length=80, required=False)
    always_confirm = serializers.BooleanField(required=False)
    sms_receipts = serializers.BooleanField(required=False)
    pin = serializers.CharField(max_length=6, required=False, allow_blank=True)
