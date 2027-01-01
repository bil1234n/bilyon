from __future__ import annotations

import time
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import phone, security, sessions
from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u, b64u_decode
from apps.core.errors import BilyonError, Forbidden, NotFound
from apps.core.idempotency import idempotency_key, run_idempotent
from apps.core.stepup import require_step_up
from apps.offline import services
from apps.offline.models import Device, OfflineAllowance, OfflineAuditLog


def _b64(value: str, code: str) -> bytes:
    try:
        return b64u_decode(value)
    except Exception as exc:  # noqa: BLE001
        raise BilyonError("Value must be base64url", code=code) from exc


def device_out(d: Device) -> dict[str, object]:
    return {"id": str(d.id), "name": d.name, "kid": d.kid, "status": d.status, "public_key": b64u(bytes(d.public_key))}


def allowance_out(a: OfflineAllowance, signed: bytes | None = None) -> dict[str, object]:
    out: dict[str, object] = {
        "id": str(a.id), "device_id": str(a.device_id), "currency": a.currency, "cap_amount": a.cap_amount,
        "spent_amount": a.spent_amount, "status": a.status, "issued_at": a.issued_at.isoformat(),
        "expires_at": a.expires_at.isoformat()}
    if signed is not None:
        out["allowance_cose"] = b64u(signed)
    return out


class DeviceSerializer(serializers.Serializer):
    name = serializers.CharField(min_length=1, max_length=80)
    public_key = serializers.CharField(max_length=128, help_text="base64url uncompressed P-256 point (65 bytes)")
    proof = serializers.CharField(max_length=128, help_text="Signature by that key over the possession text")


class DevicesView(APIView):
    @extend_schema(request=DeviceSerializer, summary="Register the key that signs offline money (always confirmed)")
    def post(self, request: Request) -> Response:
        s = DeviceSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        require_step_up(request.user, 0, {"type": "offline_key", "public_key": s.validated_data["public_key"]},
                        request.headers.get("X-Step-Up-Token"), force=True)
        d = services.register_device(request.user, s.validated_data["name"], s.validated_data["public_key"],
                                     s.validated_data["proof"])
        security.record(request.user, "DEVICE_REGISTERED", request, device_id=str(d.id), name=d.name)
        return Response(device_out(d), status=201)

    @extend_schema(summary="List my devices")
    def get(self, request: Request) -> Response:
        rows = Device.objects.filter(user=request.user).order_by("created_at")
        return Response({"items": [device_out(d) for d in rows]})


class DeviceDetailView(APIView):
    @extend_schema(request=None, summary="Revoke a device (lost phone): no new offline allowances")
    def delete(self, request: Request, device_id: uuid.UUID) -> Response:
        updated = Device.objects.filter(id=device_id, user=request.user).exclude(
            status=Device.Status.REVOKED).update(status=Device.Status.REVOKED)
        if not updated and not Device.objects.filter(id=device_id, user=request.user).exists():
            raise NotFound("Device not found", code="DEVICE_NOT_FOUND")
        if updated:
            security.record(request.user, "DEVICE_REVOKED", request, device_id=str(device_id))
        return Response(device_out(Device.objects.get(id=device_id)))


class ServerKeyView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]

    @extend_schema(summary="Public key that signs offline allowances (cache it for offline verification)")
    def get(self, request: Request) -> Response:
        return Response(cose.server_signer().announced)


class AllowanceSerializer(serializers.Serializer):
    device_id = serializers.UUIDField()
    currency = serializers.CharField(max_length=3)
    amount = serializers.IntegerField(min_value=1)


class AllowancesView(APIView):
    @extend_schema(request=AllowanceSerializer, summary="Set money aside and receive a signed offline allowance")
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        s = AllowanceSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        require_step_up(request.user, d["amount"], {"type": "offline_load", "device_id": str(d["device_id"]),
                                                    "amount": d["amount"], "currency": d["currency"].upper(),
                                                    "key": key}, request.headers.get("X-Step-Up-Token"), force=True)

        def run() -> dict[str, object]:
            a, signed = services.issue_allowance(request.user, d["device_id"], d["currency"], d["amount"], key)
            return allowance_out(a, signed)

        _, out = run_idempotent(request.user, "allowance", key, {**d, "device_id": str(d["device_id"])}, run, 201)
        return Response(out, status=201)

    @extend_schema(summary="List my allowances")
    def get(self, request: Request) -> Response:
        rows = OfflineAllowance.objects.filter(user=request.user).order_by("-issued_at")
        return Response({"items": [allowance_out(a) for a in rows]})


class LoadSerializer(DeviceSerializer):
    amount = serializers.IntegerField(min_value=1)
    currency = serializers.CharField(max_length=3)


class LoadView(APIView):
    @extend_schema(request=LoadSerializer,
                   summary="Load offline money in one confirmed step (registers this phone's key the first time)")
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        s = LoadSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        session = sessions.current(request)
        if phone.tampered(session.device if session else None):
            raise Forbidden("This phone has been modified, so money can't be kept on it. Paying online still works.",
                            code="PHONE_TAMPERED")
        require_step_up(request.user, d["amount"], {"type": "offline_load", "public_key": d["public_key"],
                                                    "amount": d["amount"], "currency": d["currency"].upper(),
                                                    "key": key}, request.headers.get("X-Step-Up-Token"), force=True)

        def run() -> dict[str, object]:
            dev = services.device_for_key(request.user, d["name"], d["public_key"], d["proof"])
            a, signed = services.issue_allowance(request.user, dev.id, d["currency"], d["amount"], key)
            security.record(request.user, "OFFLINE_LOADED", request, amount=a.cap_amount, currency=a.currency)
            return {**allowance_out(a, signed), "device": device_out(dev)}

        _, out = run_idempotent(request.user, "offline_load", key, dict(d), run, 201)
        return Response(out, status=201)


class BootstrapView(APIView):
    @extend_schema(summary="Everything a phone needs before it loses signal: our key, its identity cards, limits, "
                           "blocked phones")
    def get(self, request: Request) -> Response:
        cfg = settings.BILYON
        session = sessions.current(request)
        key = session.device_key if session else None
        ccy = cfg["HOME_CURRENCY"]
        return Response({
            "server_key": cose.server_signer().announced,
            "server_time": int(time.time()),
            "cards": services.identity_cards(request.user, key) if key and request.user.frozen_at is None else [],
            "blocked": b64u(services.blocklist()),
            "limits": {"currency": ccy, "per_payment": cfg["OFFLINE_PAYMENT_MAX_MINOR"],
                       "per_load": cfg["OFFLINE_ALLOWANCE_MAX_MINOR"], "total": cfg["OFFLINE_TOTAL_MAX_MINOR"],
                       "loaded": services.outstanding(request.user.id)}})


class ReleaseAllowanceView(APIView):
    @extend_schema(request=None, summary="Return unspent reserve after expiry + sync grace")
    def post(self, request: Request, allowance_id: uuid.UUID) -> Response:
        with transaction.atomic():
            a = OfflineAllowance.objects.select_for_update().filter(id=allowance_id, user=request.user).first()
            if a is None:
                raise NotFound("Allowance not found", code="ALLOWANCE_NOT_FOUND")
            released = services.release_allowance(a)
        return Response({"released_amount": released, "allowance": allowance_out(a)})


class BundleSerializer(serializers.Serializer):
    allowance = serializers.CharField()
    token = serializers.CharField()


class SyncSerializer(serializers.Serializer):
    bundles = BundleSerializer(many=True, min_length=1, max_length=200)


class SyncView(APIView):
    @extend_schema(request=SyncSerializer, summary="Settle offline tokens (payer or payee may submit)")
    def post(self, request: Request) -> Response:
        s = SyncSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        decoded = [(_b64(b["allowance"], "BAD_BUNDLE"), _b64(b["token"], "BAD_BUNDLE"))
                   for b in s.validated_data["bundles"]]
        return Response({"results": [r.as_dict() for r in services.sync_tokens(request.user, decoded)]})


class AuditView(APIView):
    @extend_schema(summary="Offline audit events for my devices or my submissions")
    def get(self, request: Request) -> Response:
        rows = (OfflineAuditLog.objects.filter(Q(device__user=request.user) | Q(submitted_by=request.user))
                .order_by("-id")[:100])
        return Response({"items": [{"event": r.event, "token_hash": r.token_hash, "detail": r.detail,
                                    "created_at": r.created_at.isoformat()} for r in rows]})
