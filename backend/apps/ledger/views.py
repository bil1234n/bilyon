from __future__ import annotations

import uuid

from django.conf import settings
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import security
from apps.accounts.profile_views import ProfileSerializer
from apps.accounts.services import check_public_name, get_user_by_handle
from apps.core.currency import MINOR_UNITS, validate_currency
from apps.core.errors import BilyonError, Forbidden, NotFound
from apps.core.idempotency import idempotency_key, run_idempotent
from apps.core.stepup import require_step_up
from apps.fx import services as fx
from apps.fx.models import FxQuote
from apps.ledger import history
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountKind


def account_out(a: Account) -> dict[str, object]:
    return {"id": str(a.id), "kind": a.kind, "currency": a.currency, "balance": a.balance,
            "minor_units": MINOR_UNITS[a.currency]}


class MeView(APIView):
    @extend_schema(summary="Current user and all ledger accounts")
    def get(self, request: Request) -> Response:
        u = request.user
        return Response({"user": {"id": str(u.id), "handle": u.handle, "display_name": u.display_name,
                                  "created_at": u.created_at.isoformat(), "phone": u.phone,
                                  "has_pin": bool(u.pin_hash), "always_confirm": u.always_confirm,
                                  "kyc_level": u.kyc_level, "frozen": u.frozen_at is not None,
                                  "sms_receipts": u.sms_receipts,
                                  "frozen_by_me": u.frozen_by_device_id is not None and u.frozen_at is not None,
                                  "is_agent": hasattr(u, "agent") and u.agent.status == "ACTIVE"},
                         "accounts": [account_out(a) for a in ledger.balances(u.id)]})

    @extend_schema(request=ProfileSerializer, summary="Update my profile")
    def patch(self, request: Request) -> Response:
        s = ProfileSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d, u = s.validated_data, request.user
        fields = []
        if d.get("display_name") and d["display_name"].strip() != u.display_name:
            if u.kyc_level > 0:  # people pay "Abebe Kebede (verified)": that has to stay the checked name
                raise BilyonError("Your name was checked against your ID. Contact support to change it.",
                                  code="NAME_VERIFIED")
            u.display_name = check_public_name(d["display_name"])
            fields.append("display_name")
        if "always_confirm" in d and d["always_confirm"] != u.always_confirm:
            if not d["always_confirm"]:  # relaxing a safeguard needs the PIN
                from apps.accounts.phone import check_pin

                if u.pin_hash:
                    check_pin(u.id, d.get("pin") or "", request)
            u.always_confirm = d["always_confirm"]
            fields.append("always_confirm")
        if "sms_receipts" in d:
            u.sms_receipts = d["sms_receipts"]
            fields.append("sms_receipts")
        if fields:
            u.save(update_fields=fields)
            security.record(u, "PROFILE_UPDATED", request, fields=fields)
        return self.get(request)


class OpenWalletSerializer(serializers.Serializer):
    currency = serializers.CharField(max_length=3)


class WalletsView(APIView):
    @extend_schema(request=OpenWalletSerializer, summary="Open a wallet in another currency")
    def post(self, request: Request) -> Response:
        s = OpenWalletSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return Response(account_out(ledger.wallet(request.user.id, s.validated_data["currency"])))


class DepositSerializer(serializers.Serializer):
    currency = serializers.CharField(max_length=3)
    amount = serializers.IntegerField(min_value=1, max_value=10_000_000)


class SandboxDepositView(APIView):
    """Simulated funding rail (card / bank / mobile money). Disabled in production."""

    @extend_schema(request=DepositSerializer, summary="Sandbox deposit (Idempotency-Key required)")
    def post(self, request: Request) -> Response:
        if not settings.BILYON["SANDBOX_DEPOSITS"]:
            raise Forbidden("Sandbox deposits are disabled", code="SANDBOX_DISABLED")
        key = idempotency_key(request)
        s = DepositSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        uid = request.user.id

        def run() -> dict[str, object]:
            dst = ledger.wallet(uid, d["currency"])
            entry, _ = ledger.transfer(source=ledger.system(AccountKind.FUNDING, d["currency"]), destination=dst,
                                       amount=d["amount"], kind="DEPOSIT", idempotency_key=f"deposit:{uid}:{key}")
            dst.refresh_from_db(fields=["balance"])
            return {"entry_id": str(entry.id), "balance": dst.balance}

        _, out = run_idempotent(request.user, "deposit", key, dict(d), run)
        return Response(out)


class TransferSerializer(serializers.Serializer):
    to_handle = serializers.CharField(max_length=40)
    amount = serializers.IntegerField(min_value=1, help_text="Minor units (ignored when quote_id is given)")
    currency = serializers.CharField(max_length=3)
    quote_id = serializers.UUIDField(required=False, allow_null=True)
    memo = serializers.CharField(max_length=140, required=False, allow_blank=True, default="")


class TransferView(APIView):
    @extend_schema(request=TransferSerializer, summary="Pay an @handle (Idempotency-Key; step-up above threshold)")
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        s = TransferSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        user = request.user
        to = get_user_by_handle(d["to_handle"])
        if to.id == user.id:
            raise BilyonError("Cannot pay yourself", code="SELF_TRANSFER")
        currency, amount, quote_id = validate_currency(d["currency"]), d["amount"], d.get("quote_id")
        if quote_id:
            # The quote, not the request body, decides how much leaves the sender's wallet.
            q = FxQuote.objects.filter(id=quote_id, user=user).first()
            if q is None:
                raise NotFound("Quote not found", code="FX_QUOTE_NOT_FOUND")
            amount, currency = q.sell_amount, q.sell_currency
            fx.expire_if_stale(quote_id)
        intent = {"type": "transfer", "to": to.handle, "amount": amount, "currency": currency,
                  "quote_id": str(quote_id) if quote_id else None, "idempotency_key": key}
        require_step_up(user, amount, intent, request.headers.get("X-Step-Up-Token"))

        def run() -> dict[str, object]:
            if quote_id:
                entry = fx.execute_quote(quote=fx.lock_quote(quote_id, user.id), payee_id=to.id,
                                         idempotency_key=f"{user.id}:{key}")
            else:
                entry, _ = ledger.transfer(source=ledger.wallet(user.id, currency),
                                           destination=ledger.wallet(to.id, currency), amount=amount, kind="P2P",
                                           idempotency_key=f"p2p:{user.id}:{key}", metadata={"memo": d["memo"]},
                                           limit_payer=user.id)
            return {"entry_id": str(entry.id), "to": to.handle, "status": "SETTLED"}

        body = {**d, "quote_id": str(quote_id) if quote_id else None}
        code, out = run_idempotent(user, "transfer", key, body, run, 201)
        return Response(out, status=200 if out.get("idempotent_replay") else code)


class TransactionsView(APIView):
    @extend_schema(parameters=[
        OpenApiParameter("limit", int), OpenApiParameter("cursor", str),
        OpenApiParameter("currency", str), OpenApiParameter("direction", str, enum=["in", "out"]),
        OpenApiParameter("kind", str), OpenApiParameter("wallet_only", bool)],
        summary="Transaction history (keyset-paginated; follow next_cursor)", operation_id="transactions_list")
    def get(self, request: Request) -> Response:
        qp = request.query_params
        try:
            limit = int(qp.get("limit", 50))
        except ValueError as exc:
            raise BilyonError("limit must be an integer", code="VALIDATION_ERROR") from exc
        return Response(history.page(request.user.id, limit=limit, cursor=qp.get("cursor"),
                                     currency=qp.get("currency"), direction=qp.get("direction"), kind=qp.get("kind"),
                                     wallet_only=qp.get("wallet_only") in ("1", "true", "True")))


class TransactionDetailView(APIView):
    @extend_schema(summary="One transaction: my legs, counterparty and metadata", operation_id="transactions_detail")
    def get(self, request: Request, entry_id: uuid.UUID) -> Response:
        return Response(history.detail(request.user.id, entry_id))
