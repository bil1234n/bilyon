from __future__ import annotations

import uuid
from typing import Any, ClassVar

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.errors import Forbidden, NotFound
from apps.core.idempotency import idempotency_key, run_idempotent
from apps.core.stepup import require_step_up
from apps.core.throttle import hit
from apps.merchants.views import MerchantApiView, MerchantContext, merchant_from, mode_from
from apps.settlements import bulk, services, transfers
from apps.settlements.models import BankPayout, BulkPayout


def _valid(cls: type[serializers.Serializer], request: Request) -> dict[str, Any]:
    s = cls(data=request.data)
    s.is_valid(raise_exception=True)
    return dict(s.validated_data)


class AccountSerializer(serializers.Serializer):
    bank = serializers.CharField(max_length=16)
    account_number = serializers.CharField(max_length=30)


class BankPayoutSerializer(serializers.Serializer):
    amount = serializers.IntegerField(min_value=1)
    bank_account_id = serializers.UUIDField(required=False)


def _owner(request: Request) -> Any:
    """Payout destinations are managed by the owner's app session only (these views don't accept API keys)."""
    from apps.merchants import services as merchants

    return merchants.merchant_of(request.user)


class BanksView(APIView):
    authentication_classes: ClassVar[list] = []  # not a secret, and both the app and a business's server need it
    permission_classes: ClassVar[list] = [AllowAny]

    @extend_schema(summary="Banks and wallets you can pay out to", operation_id="banks_list")
    def get(self, request: Request) -> Response:
        return Response({"items": services.banks()})


class ResolveView(APIView):
    @extend_schema(request=AccountSerializer, summary="Look up the account holder's name", operation_id="bank_resolve")
    def post(self, request: Request) -> Response:
        d = _valid(AccountSerializer, request)
        hit(f"bank-name:{request.user.id}", 40, 3600, "That's a lot of accounts. Try again in an hour.")
        return Response(services.resolve(d["bank"], d["account_number"]))


class BankTransferSerializer(AccountSerializer):
    account_name = serializers.CharField(max_length=120, help_text="The name the lookup gave, exactly: what the sender saw")
    amount = serializers.IntegerField(min_value=1, help_text="Santim that should arrive; the fee comes on top")
    note = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")


class TransferLookupView(APIView):
    @extend_schema(request=AccountSerializer, summary="Whose bank account is this? And what does sending cost?",
                   operation_id="bank_transfer_lookup")
    def post(self, request: Request) -> Response:
        d = _valid(AccountSerializer, request)
        return Response(transfers.look_up(request.user, d["bank"], d["account_number"]))


class TransfersView(APIView):
    @extend_schema(summary="My transfers to banks, the banks, and accounts I used before", operation_id="bank_transfers")
    def get(self, request: Request) -> Response:
        return Response(transfers.overview(request.user))

    @extend_schema(request=BankTransferSerializer, operation_id="bank_transfer_create",
                   summary="Send from my wallet to a bank account, telebirr or M-PESA (confirmed, Idempotency-Key)")
    def post(self, request: Request) -> Response:
        key, d = idempotency_key(request), _valid(BankTransferSerializer, request)
        account = "".join(c for c in d["account_number"] if c.isdigit())
        require_step_up(request.user, d["amount"] + transfers.fee(), {
            "type": "bank_transfer", "bank": d["bank"], "account": account, "name": d["account_name"], "amount": d["amount"],
            "fee": transfers.fee(), "currency": "ETB", "key": key}, request.headers.get("X-Step-Up-Token"), force=True)
        _, data = run_idempotent(request.user, "bank_transfer", key, d, lambda: transfers.out(transfers.create(
            request.user, bank=d["bank"], account=account, name=d["account_name"], amount=d["amount"], note=d["note"],
            key=key)), status_code=201)
        transfers.hand_over(data["id"])  # committed above; the sweeper does it if we die here
        return Response(transfers.out(transfers.get(request.user, uuid.UUID(data["id"]))), status=201)


class TransferView(APIView):
    @extend_schema(summary="One transfer to a bank", operation_id="bank_transfer")
    def get(self, request: Request, transfer_id: uuid.UUID) -> Response:
        return Response(transfers.out(transfers.get(request.user, transfer_id)))


class BankAccountsView(APIView):
    @extend_schema(summary="My business's payout accounts", operation_id="bank_accounts_list")
    def get(self, request: Request) -> Response:
        return Response({"items": [services.account_out(a) for a in services.accounts(_owner(request))]})

    @extend_schema(
        request=AccountSerializer,
        summary="Add a payout account (name verified with the bank)",
        operation_id="bank_accounts_add",
    )
    def post(self, request: Request) -> Response:
        d = _valid(AccountSerializer, request)
        a = services.add_account(_owner(request), request.user, d["bank"], d["account_number"])
        return Response(services.account_out(a), status=201)


class BankAccountDetailView(APIView):
    @extend_schema(request=None, summary="Make this the default payout account", operation_id="bank_accounts_default")
    def post(self, request: Request, account_id: uuid.UUID) -> Response:
        return Response(services.account_out(services.set_default(_owner(request), account_id)))

    @extend_schema(summary="Remove a payout account", operation_id="bank_accounts_remove")
    def delete(self, request: Request, account_id: uuid.UUID) -> Response:
        services.remove_account(_owner(request), account_id)
        return Response(status=204)


class PayoutsView(MerchantApiView):
    @extend_schema(summary="Bank payouts", operation_id="bank_payouts_list")
    def get(self, request: Request) -> Response:
        if not mode_from(request):
            return Response({"items": []})
        rows = BankPayout.objects.filter(merchant=merchant_from(request)).order_by("-created_at")[:100]
        return Response({"items": [services.out(p) for p in rows]})

    @extend_schema(
        request=BankPayoutSerializer,
        summary="Pay out to a bank account (Idempotency-Key)",
        operation_id="bank_payouts_create",
    )
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        d = _valid(BankPayoutSerializer, request)
        if not mode_from(request):
            raise Forbidden("Payouts move real money, so they're live-mode only", code="LIVE_ONLY")
        m = merchant_from(request)

        def run() -> dict[str, Any]:
            actor = request.user if request.user.id == m.owner_id else None
            return services.out(services.create_payout(m, d["amount"], d.get("bank_account_id"), actor, key))

        status, data = run_idempotent(m.owner, "bank_payout", key, d, run, status_code=201)
        return Response(data, status=status)


class PayoutDetailView(MerchantApiView):
    @extend_schema(summary="A bank payout", operation_id="bank_payouts_get")
    def get(self, request: Request, payout_id: uuid.UUID) -> Response:
        p = BankPayout.objects.filter(id=payout_id, merchant=merchant_from(request)).first()
        if p is None:
            raise NotFound("Payout not found", code="PAYOUT_NOT_FOUND")
        return Response(services.out(p))


# --- paying many people at once -----------------------------------------------------------------------------------
class BulkItemSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    phone_number = serializers.CharField(max_length=24, required=False, help_text="Pays their Bilyon wallet")
    bank = serializers.CharField(max_length=16, required=False, help_text="Or a bank from GET /v1/banks ...")
    account_number = serializers.CharField(max_length=30, required=False, help_text="... and the account there")
    amount = serializers.IntegerField(min_value=1, help_text="Minor units (santim)")
    note = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")


class BulkCreateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=80)
    items = BulkItemSerializer(many=True, allow_empty=False)


class BulkApproveSerializer(serializers.Serializer):
    amount = serializers.IntegerField(min_value=1, help_text="The total with fees, exactly as shown")
    count = serializers.IntegerField(min_value=1)
    accept_different_names = serializers.BooleanField(default=False)


class BulkPayoutsView(MerchantApiView):
    team_perms: ClassVar[dict[str, str]] = {"GET": "payouts", "POST": "payouts"}

    @extend_schema(summary="Lists of people to pay", operation_id="bulk_payouts_list")
    def get(self, request: Request) -> Response:
        if not mode_from(request):
            return Response({"items": []})
        rows = BulkPayout.objects.select_related("merchant", "created_by").filter(merchant=merchant_from(request))[:50]
        return Response({"items": [bulk.out(b) for b in rows]})

    @extend_schema(request=BulkCreateSerializer, operation_id="bulk_payouts_create",
                   summary="Prepare a list of people to pay (Idempotency-Key). The owner approves it on their phone")
    def post(self, request: Request) -> Response:
        key = idempotency_key(request)
        d = _valid(BulkCreateSerializer, request)
        if not mode_from(request):
            raise Forbidden("Payouts move real money, so they're live-mode only", code="LIVE_ONLY")
        m, by_key = merchant_from(request), isinstance(request.auth, MerchantContext)

        def run() -> dict[str, Any]:
            return bulk.out(bulk.create(m, None if by_key else request.user, d["title"], [dict(i) for i in d["items"]],
                                        "api" if by_key else "app"))

        status, data = run_idempotent(m.owner, "bulk_payout", key, d, run, status_code=201)
        return Response(data, status=status)


class BulkPayoutView(MerchantApiView):
    team_perms: ClassVar[dict[str, str]] = {"GET": "payouts"}

    @extend_schema(summary="One list, person by person", operation_id="bulk_payouts_get")
    def get(self, request: Request, batch_id: uuid.UUID) -> Response:
        return Response(bulk.out(bulk.get(merchant_from(request), batch_id), items=True))


class BulkCancelView(MerchantApiView):
    team_perms: ClassVar[dict[str, str]] = {"POST": "payouts"}

    @extend_schema(request=None, summary="Throw a list away before it's approved", operation_id="bulk_payouts_cancel")
    def post(self, request: Request, batch_id: uuid.UUID) -> Response:
        return Response(bulk.out(bulk.cancel(merchant_from(request), batch_id)))


class BulkApproveView(APIView):
    """The owner's own signed-in phone only: no API keys, no dashboard sessions."""

    @extend_schema(request=BulkApproveSerializer, summary="Approve and send a list (fingerprint or PIN, always)",
                   operation_id="bulk_payouts_approve")
    def post(self, request: Request, batch_id: uuid.UUID) -> Response:
        d = _valid(BulkApproveSerializer, request)
        require_step_up(request.user, d["amount"], {"type": "bulk_payout", "batch_id": str(batch_id),
                                                    "amount": d["amount"], "count": d["count"]},
                        request.headers.get("X-Step-Up-Token"), force=True)
        b = bulk.approve(request.user, batch_id, amount=d["amount"], count=d["count"],
                         accept_different=d["accept_different_names"])
        b.refresh_from_db()
        return Response(bulk.out(b, items=True))
