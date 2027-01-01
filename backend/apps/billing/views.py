"""Billing HTTP API: merchants manage links, invoices, plans and subscriptions (secret key or owner session);
customers open links/invoices and manage their subscriptions in the app."""

from __future__ import annotations

import uuid
from typing import Any

from django.db.models import Q
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.billing import services
from apps.billing.models import Invoice, PaymentLink, Plan, Subscription
from apps.core.errors import BilyonError, NotFound
from apps.core.pagetext import EN, pick
from apps.core.stepup import require_step_up
from apps.merchants import services as merchants
from apps.merchants.views import MerchantApiView, merchant_from, mode_from


def _valid(cls: type[serializers.Serializer], request: Request, partial: bool = False) -> dict[str, Any]:
    s = cls(data=request.data, partial=partial)
    s.is_valid(raise_exception=True)
    return dict(s.validated_data)


class LinkSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=80)
    currency = serializers.CharField(max_length=3)
    amount = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    min_amount = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    description = serializers.CharField(max_length=240, required=False, allow_blank=True, default="")
    max_payments = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    success_message = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class LinkPatchSerializer(serializers.Serializer):
    active = serializers.BooleanField()


class LineItemSerializer(serializers.Serializer):
    description = serializers.CharField(max_length=120)
    quantity = serializers.IntegerField(min_value=1, default=1)
    unit_amount = serializers.IntegerField(min_value=1)


class InvoiceSerializer(serializers.Serializer):
    customer_name = serializers.CharField(max_length=120)
    customer_phone = serializers.CharField(max_length=24, required=False, allow_blank=True, default="")
    customer_email = serializers.EmailField(required=False, allow_blank=True, default="")
    currency = serializers.CharField(max_length=3)
    items = LineItemSerializer(many=True)
    due_date = serializers.DateField()
    memo = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    tax_bps = serializers.IntegerField(min_value=0, max_value=5000, default=0)
    send = serializers.BooleanField(default=False)


class PlanSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    amount = serializers.IntegerField(min_value=1)
    currency = serializers.CharField(max_length=3)
    interval = serializers.ChoiceField(choices=Plan.Interval.choices, default="month")
    interval_count = serializers.IntegerField(min_value=1, max_value=12, default=1)
    trial_days = serializers.IntegerField(min_value=0, max_value=90, default=0)
    description = serializers.CharField(max_length=240, required=False, allow_blank=True, default="")


class CancelSerializer(serializers.Serializer):
    immediately = serializers.BooleanField(default=False)


class AmountSerializer(serializers.Serializer):
    amount = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class SubscribeSerializer(serializers.Serializer):
    plan_id = serializers.UUIDField()


# --- merchant: payment links ------------------------------------------------------------------------------------
class LinksView(MerchantApiView):
    @extend_schema(summary="List payment links", operation_id="links_list")
    def get(self, request: Request) -> Response:
        rows = (
            PaymentLink.objects.select_related("merchant")
            .filter(merchant=merchant_from(request), livemode=mode_from(request))
            .order_by("-created_at")
        )
        return Response({"items": [services.link_out(x) for x in rows[:200]]})

    @extend_schema(request=LinkSerializer, summary="Create a reusable payment link", operation_id="links_create")
    def post(self, request: Request) -> Response:
        d = _valid(LinkSerializer, request)
        link = services.create_link(merchant_from(request), livemode=mode_from(request), **d)
        return Response(services.link_out(link), status=201)


class LinkDetailView(MerchantApiView):
    def _get(self, request: Request, link_id: uuid.UUID) -> PaymentLink:
        link = (
            PaymentLink.objects.select_related("merchant").filter(id=link_id, merchant=merchant_from(request)).first()
        )
        if link is None:
            raise NotFound("Link not found", code="LINK_NOT_FOUND")
        return link

    @extend_schema(summary="A payment link", operation_id="links_get")
    def get(self, request: Request, link_id: uuid.UUID) -> Response:
        return Response(services.link_out(self._get(request, link_id)))

    @extend_schema(request=LinkPatchSerializer, summary="Activate / deactivate a link", operation_id="links_update")
    def patch(self, request: Request, link_id: uuid.UUID) -> Response:
        link = self._get(request, link_id)
        link.active = _valid(LinkPatchSerializer, request)["active"]
        link.save(update_fields=["active"])
        return Response(services.link_out(link))


# --- merchant: invoices -----------------------------------------------------------------------------------------
class InvoicesView(MerchantApiView):
    @extend_schema(summary="List invoices", operation_id="invoices_list")
    def get(self, request: Request) -> Response:
        rows = Invoice.objects.select_related("merchant").filter(
            merchant=merchant_from(request), livemode=mode_from(request)
        )
        if st := request.query_params.get("status"):
            rows = rows.filter(status=st.upper())
        return Response({"items": [services.invoice_out(x) for x in rows.order_by("-created_at")[:200]]})

    @extend_schema(
        request=InvoiceSerializer,
        summary="Create an invoice (send=true texts the customer)",
        operation_id="invoices_create",
    )
    def post(self, request: Request) -> Response:
        d = _valid(InvoiceSerializer, request)
        inv = services.create_invoice(merchant_from(request), livemode=mode_from(request), **d)
        return Response(services.invoice_out(inv), status=201)


class InvoiceActionView(MerchantApiView):
    @extend_schema(request=None, summary="send | void | mark_uncollectible", operation_id="invoices_action")
    def post(self, request: Request, invoice_id: uuid.UUID, action: str) -> Response:
        inv = Invoice.objects.select_related("merchant").filter(id=invoice_id, merchant=merchant_from(request)).first()
        if inv is None:
            raise NotFound("Invoice not found", code="INVOICE_NOT_FOUND")
        if action == "send":
            inv = services.send_invoice(inv)
        elif action in ("void", "mark_uncollectible"):
            inv = services.void_invoice(inv, uncollectible=action == "mark_uncollectible")
        else:
            raise NotFound("Unknown action", code="NOT_FOUND")
        return Response(services.invoice_out(inv))


# --- merchant: plans & subscriptions ----------------------------------------------------------------------------
class PlansView(MerchantApiView):
    @extend_schema(summary="List plans", operation_id="plans_list")
    def get(self, request: Request) -> Response:
        rows = (
            Plan.objects.select_related("merchant")
            .filter(merchant=merchant_from(request), livemode=mode_from(request))
            .order_by("-created_at")
        )
        return Response({"items": [services.plan_out(x) for x in rows]})

    @extend_schema(request=PlanSerializer, summary="Create a subscription plan", operation_id="plans_create")
    def post(self, request: Request) -> Response:
        d = _valid(PlanSerializer, request)
        return Response(
            services.plan_out(services.create_plan(merchant_from(request), livemode=mode_from(request), **d)),
            status=201,
        )


class MerchantSubscriptionsView(MerchantApiView):
    @extend_schema(summary="Subscriptions to my plans", operation_id="merchant_subscriptions_list")
    def get(self, request: Request) -> Response:
        rows = (
            Subscription.objects.select_related("plan__merchant", "customer")
            .filter(plan__merchant=merchant_from(request), plan__livemode=mode_from(request))
            .order_by("-created_at")
        )
        if st := request.query_params.get("status"):
            rows = rows.filter(status=st.upper())
        return Response({"items": [services.sub_out(s) for s in rows[:200]]})


class MerchantSubscriptionCancelView(MerchantApiView):
    @extend_schema(
        request=CancelSerializer,
        summary="Cancel a customer's subscription",
        operation_id="merchant_subscriptions_cancel",
    )
    def post(self, request: Request, sub_id: uuid.UUID) -> Response:
        d = _valid(CancelSerializer, request)
        sub = services.get_sub_for_merchant(merchant_from(request), sub_id)
        return Response(services.sub_out(services.cancel(sub, immediately=d["immediately"], reason="merchant")))


# --- customers (app) --------------------------------------------------------------------------------------------
class PayLinkView(APIView):
    @extend_schema(summary="A payment link as the customer sees it", operation_id="pay_link_get")
    def get(self, request: Request, slug: str) -> Response:
        return Response(services.link_out(services.get_link(slug)))

    @extend_schema(
        request=AmountSerializer,
        summary="Open a checkout for this link (then confirm it with PIN)",
        operation_id="pay_link_checkout",
    )
    def post(self, request: Request, slug: str) -> Response:
        d = _valid(AmountSerializer, request)
        return Response(merchants.out(services.checkout_for_link(services.get_link(slug), d.get("amount"))), status=201)


class PayInvoiceView(APIView):
    def _get(self, invoice_id: uuid.UUID) -> Invoice:
        inv = Invoice.objects.select_related("merchant").filter(id=invoice_id).first()
        if inv is None or inv.status == Invoice.Status.DRAFT:
            raise NotFound("Invoice not found", code="INVOICE_NOT_FOUND")
        return inv

    @extend_schema(summary="An invoice as the customer sees it", operation_id="pay_invoice_get")
    def get(self, request: Request, invoice_id: uuid.UUID) -> Response:
        return Response(services.invoice_out(self._get(invoice_id)))

    @extend_schema(
        request=None,
        summary="Open a checkout for this invoice (then confirm it with PIN)",
        operation_id="pay_invoice_checkout",
    )
    def post(self, request: Request, invoice_id: uuid.UUID) -> Response:
        return Response(merchants.out(services.checkout_for_invoice(self._get(invoice_id))), status=201)


class MyInvoicesView(APIView):
    @extend_schema(summary="Invoices sent to me", operation_id="my_invoices")
    def get(self, request: Request) -> Response:
        rows = (
            Invoice.objects.select_related("merchant")
            .filter(Q(customer=request.user) | Q(customer_phone=request.user.phone or "__none__"), livemode=True)
            .exclude(status=Invoice.Status.DRAFT)
            .order_by("-created_at")[:50]
        )
        return Response({"items": [services.invoice_out(x) for x in rows]})


class PlanPublicView(APIView):
    @extend_schema(summary="A plan before subscribing", operation_id="pay_plan_get")
    def get(self, request: Request, plan_id: uuid.UUID) -> Response:
        p = Plan.objects.select_related("merchant").filter(id=plan_id, active=True).first()
        if p is None:
            raise NotFound("This plan isn't available", code="PLAN_NOT_FOUND")
        return Response(services.plan_out(p))


class MySubscriptionsView(APIView):
    @extend_schema(summary="My subscriptions", operation_id="my_subscriptions_list")
    def get(self, request: Request) -> Response:
        rows = (
            Subscription.objects.select_related("plan__merchant", "customer")
            .filter(customer=request.user)
            .order_by("-created_at")
        )
        return Response({"items": [services.sub_out(s) for s in rows[:100]]})

    @extend_schema(
        request=SubscribeSerializer,
        summary="Subscribe: approve recurring charges with PIN",
        operation_id="my_subscriptions_create",
    )
    def post(self, request: Request) -> Response:
        d = _valid(SubscribeSerializer, request)
        plan = Plan.objects.filter(id=d["plan_id"]).first()
        if plan is None:
            raise NotFound("This plan isn't available", code="PLAN_NOT_FOUND")
        # The mandate is always confirmed, whatever the amount: it authorises future charges.
        require_step_up(
            request.user,
            plan.amount,
            {
                "type": "mandate",
                "plan_id": str(plan.id),
                "amount": plan.amount,
                "currency": plan.currency,
                "interval": plan.interval,
                "interval_count": plan.interval_count,
            },
            request.headers.get("X-Step-Up-Token"),
            force=True,
        )
        return Response(services.sub_out(services.subscribe(request.user, plan.id)), status=201)


class MySubscriptionCancelView(APIView):
    @extend_schema(
        request=CancelSerializer,
        summary="Cancel my subscription (end of period by default)",
        operation_id="my_subscriptions_cancel",
    )
    def post(self, request: Request, sub_id: uuid.UUID) -> Response:
        d = _valid(CancelSerializer, request)
        sub = services.get_sub_for_customer(request.user, sub_id)
        return Response(services.sub_out(services.cancel(sub, immediately=d["immediately"], reason="customer")))


# --- hosted pages -----------------------------------------------------------------------------------------------
def _uuid(text: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(text)
    except ValueError:
        return None


def link_page(request: HttpRequest, slug: str) -> HttpResponse:
    """A business's payment link: a fixed amount goes straight to a fresh checkout, otherwise ask for the amount first.
    Money one person sent another as a link lives under /l/ too, with a uuid."""
    lang, t = pick(request)
    if link_id := _uuid(slug):
        return render(request, "links/claim.html", {"t": t, "lang": lang, "page": {
            "id": str(link_id), "words": {"sent_you": t["sent_you"], "until": t["until"]}}})
    try:
        link = services.get_link(slug)
        if request.method == "POST" or link.amount is not None:
            amount = None
            if link.amount is None:
                from apps.dashboard.views import _minor

                amount = _minor(request.POST.get("amount", ""), link.currency)
            p = services.checkout_for_link(link, amount)
            return redirect(f"/checkout/{p.id}" + (f"?lang={lang}" if request.GET.get("lang") else ""))
    except BilyonError as exc:
        link = PaymentLink.objects.select_related("merchant").filter(slug=slug).first()
        return render(request, "billing/link.html", {"t": t, "lang": lang, "error": exc.message, "link": link},
                      status=getattr(exc, "status_code", 400))
    least = t["least"].replace("{amount}", f"{link.min_amount / 100:,.2f} Br") if link.min_amount else ""
    return render(request, "billing/link.html", {"t": t, "lang": lang, "link": link, "least": least})


def invoice_page(request: HttpRequest, invoice_id: uuid.UUID) -> HttpResponse:
    inv = Invoice.objects.select_related("merchant").filter(id=invoice_id).exclude(status=Invoice.Status.DRAFT).first()
    if inv is None:
        return render(request, "billing/invoice.html", {"missing": True, "t": EN}, status=404)
    ctx = {"inv": inv, "data": services.invoice_out(inv), "t": EN}
    if request.method == "POST":
        try:
            return redirect(f"/checkout/{services.checkout_for_invoice(inv).id}")
        except BilyonError as exc:
            ctx["error"] = exc.message
    return render(request, "billing/invoice.html", ctx)
