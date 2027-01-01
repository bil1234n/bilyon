"""Operations back-office (`/ops/`), for Bilyon staff only (`is_staff`). Same two-factor sign-in as the dashboard.

Queues: KYC reviews, open fraud cases, adjustments waiting for a second approver. Tools: user lookup (balances,
history, security, KYC, freeze/unfreeze, clear a PIN lockout), merchants (suspend/reactivate), platform totals, and
the append-only audit log of every staff action.
"""

from __future__ import annotations

import base64
import uuid
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.http import HttpRequest, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.utils import timezone

from apps.accounts.models import SecurityEvent, User
from apps.bills import services as bills
from apps.bills.models import BillPayment
from apps.compliance import services
from apps.compliance.models import Adjustment, AuditLog, BusinessCheck, KycSubmission, RiskCase
from apps.core.errors import BilyonError
from apps.dashboard.views import _idle
from apps.disputes import services as disputes_svc
from apps.disputes.models import Dispute
from apps.ledger import history, reconcile
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountKind
from apps.merchants.models import Merchant, Payment
from apps.methods import catalog
from apps.methods import services as outside
from apps.methods.models import PaymentAttempt

NAV = [
    ("home", "Overview"),
    ("kyc", "KYC reviews"),
    ("business", "Business checks"),
    ("cases", "Risk cases"),
    ("adjustments", "Adjustments"),
    ("disputes", "Disputes"),
    ("bills", "Bill payments"),
    ("outside", "Outside payments"),
    ("agents", "Agents"),
    ("ledger", "Ledger"),
    ("users", "Users"),
    ("merchants", "Merchants"),
    ("audit", "Audit log"),
]


def staff_page(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    @wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not request.user.is_authenticated or _idle(request):
            return redirect(f"/dashboard/login?next={request.path}")
        if not request.user.is_staff:
            return HttpResponseForbidden("Operations staff only")
        if settings.BILYON["STAFF_REQUIRE_2FA"] and request.user.totp_enabled_at is None:
            messages.info(request, "Staff accounts need two-step sign-in. Set it up to continue.")
            return redirect("dash:security")
        return view(request, *args, **kwargs)

    return wrapped


def page(request: HttpRequest, template: str, section: str, **ctx: Any) -> HttpResponse:
    counts = {
        "kyc": KycSubmission.objects.filter(status="PENDING").count(),
        "business": BusinessCheck.objects.filter(status="PENDING").count(),
        "cases": RiskCase.objects.filter(status="OPEN").count(),
        "adjustments": Adjustment.objects.filter(status="PENDING").count(),
        "disputes": Dispute.objects.filter(status=Dispute.Status.UNDER_REVIEW).count(),
        "bills": bills.needs_review().count(),
        "outside": outside.stuck().count(),
    }
    return render(request, f"ops/{template}", {"nav": NAV, "section": section, "counts": counts, **ctx})


def _act(request: HttpRequest, fn: Callable[[], Any], ok: str) -> None:
    try:
        fn()
        messages.success(request, ok)
    except BilyonError as exc:
        messages.error(request, exc.message)


@staff_page
def home(request: HttpRequest) -> HttpResponse:
    day = timezone.now() - timezone.timedelta(hours=24)
    paid = Payment.objects.filter(livemode=True, status="SUCCEEDED", paid_at__gte=day)
    fees = Account.objects.filter(kind=AccountKind.FEE_REVENUE).values("currency").annotate(v=Sum("balance"))
    stats = {
        "users": User.objects.count(),
        "new_users": User.objects.filter(created_at__gte=day).count(),
        "merchants": Merchant.objects.count(),
        "frozen": User.objects.filter(frozen_at__isnull=False).count(),
        "volume": paid.values("currency").annotate(v=Sum("amount"), n=Count("id")),
        "fees": fees,
        "kyc_levels": User.objects.values("kyc_level").annotate(n=Count("id")).order_by("kyc_level"),
        "blocked_24h": RiskCase.objects.filter(decision="BLOCK", created_at__gte=day).count(),
    }
    return page(
        request,
        "home.html",
        "home",
        s=stats,
        recent_cases=RiskCase.objects.select_related("user").order_by("-created_at")[:8],
    )


@staff_page
def kyc(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        sid = uuid.UUID(request.POST["id"])
        approve = request.POST.get("decision") == "approve"
        _act(
            request,
            lambda: services.review_kyc(request.user, sid, approve, request.POST.get("reason", ""), request),
            "Approved" if approve else "Rejected",
        )
        return redirect("ops:kyc")
    status = request.GET.get("status", "PENDING")
    rows = KycSubmission.objects.select_related("user", "reviewer").filter(status=status).order_by("created_at")[:100]
    docs = {
        str(r.id): f"data:{r.document_type};base64,{base64.b64encode(r.document_plain or b'').decode()}"
        for r in rows
        if r.document_image
    }
    return page(request, "kyc.html", "kyc", rows=rows, docs=docs, status=status)


@staff_page
def business(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        cid, approve = uuid.UUID(request.POST["id"]), request.POST.get("decision") == "approve"
        _act(
            request,
            lambda: services.review_business(request.user, cid, approve, request.POST.get("reason", ""), request),
            "Approved. Customers now see the green tick." if approve else "Rejected",
        )
        return redirect("ops:business")
    status = request.GET.get("status", "PENDING")
    rows = (BusinessCheck.objects.select_related("merchant__owner", "reviewer").filter(status=status)
            .order_by("created_at")[:100])
    docs = {str(r.id): f"data:{r.licence_type};base64,{base64.b64encode(r.licence_plain).decode()}" for r in rows}
    return page(request, "business.html", "business", rows=rows, docs=docs, status=status)


@staff_page
def cases(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        cid = uuid.UUID(request.POST["id"])
        _act(
            request,
            lambda: services.resolve_case(
                request.user, cid, request.POST.get("resolution", ""), request.POST.get("freeze") == "1", request
            ),
            "Case closed",
        )
        return redirect("ops:cases")
    status = request.GET.get("status", "OPEN")
    rows = (
        RiskCase.objects.select_related("user", "resolved_by")
        .filter(status=status)
        .order_by("-score", "-created_at")[:200]
    )
    return page(request, "cases.html", "cases", rows=rows, status=status)


@staff_page
def adjustments(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        if request.POST.get("action") == "request":
            from apps.dashboard.views import _minor

            def make() -> None:
                u = User.objects.filter(
                    Q(handle=request.POST.get("user", "").lstrip("@")) | Q(phone=request.POST.get("user", ""))
                ).first()
                if u is None:
                    raise BilyonError("No user with that handle or phone")
                cur = request.POST.get("currency", "ETB").upper()
                amt = _minor(request.POST.get("amount", "").lstrip("-"), cur)
                services.request_adjustment(
                    request.user,
                    u.id,
                    cur,
                    -amt if request.POST.get("direction") == "debit" else amt,
                    request.POST.get("reason", ""),
                    request,
                )

            _act(request, make, "Adjustment requested. Another staff member must approve it.")
        else:
            aid = uuid.UUID(request.POST["id"])
            approve = request.POST.get("decision") == "approve"
            _act(
                request,
                lambda: services.decide_adjustment(request.user, aid, approve, request),
                "Approved and posted" if approve else "Rejected",
            )
        return redirect("ops:adjustments")
    rows = Adjustment.objects.select_related("user", "requested_by", "decided_by").order_by("-created_at")[:100]
    return page(request, "adjustments.html", "adjustments", rows=rows)


@staff_page
def users(request: HttpRequest) -> HttpResponse:
    q = request.GET.get("q", "").strip()
    rows = User.objects.all()
    if q:
        rows = rows.filter(Q(handle__icontains=q.lstrip("@")) | Q(phone__contains=q) | Q(display_name__icontains=q))
    if request.GET.get("frozen"):
        rows = rows.filter(frozen_at__isnull=False)
    return page(request, "users.html", "users", rows=rows.order_by("-created_at")[:100], q=q)


@staff_page
def user_detail(request: HttpRequest, user_id: uuid.UUID) -> HttpResponse:
    u = User.objects.filter(id=user_id).first()
    if u is None:
        messages.error(request, "User not found")
        return redirect("ops:users")
    if request.method == "POST":
        a = request.POST.get("action")
        if a in ("freeze", "unfreeze"):
            _act(
                request,
                lambda: services.set_frozen(request.user, u.id, a == "freeze", request.POST.get("reason", ""), request),
                "Account updated",
            )
        elif a == "clear_lockout":
            User.objects.filter(id=u.id).update(pin_failed_attempts=0, pin_locked_until=None)
            services.audit(request.user, "user.clear_pin_lockout", "user", u.id, request)
            messages.success(request, "PIN lockout cleared")
        return redirect("ops:user", user_id=u.id)
    return page(
        request,
        "user.html",
        "users",
        u=u,
        balances=ledger.balances(u.id),
        txs=history.page(u, limit=20)["items"],
        events=SecurityEvent.objects.filter(user=u).order_by("-created_at")[:20],
        kyc=u.kyc_submissions.order_by("-created_at")[:5],
        cases=RiskCase.objects.filter(user=u).order_by("-created_at")[:10],
        merchant=Merchant.objects.filter(owner=u).first(),
    )


@staff_page
def merchants(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        m = Merchant.objects.filter(id=request.POST.get("id")).first()
        if m and request.POST.get("action") == "verify":
            m.verified_at = None if m.verified_at else timezone.now()
            m.save(update_fields=["verified_at"])
            did = "verified" if m.verified_at else "unverified"
            services.audit(request.user, f"merchant.{did}", "merchant", m.id, request,
                           reason=request.POST.get("reason", ""))
            messages.success(request, f"{m.name} is now {did}")
        elif m:
            m.status = Merchant.Status.SUSPENDED if m.status == Merchant.Status.ACTIVE else Merchant.Status.ACTIVE
            m.save(update_fields=["status"])
            services.audit(
                request.user,
                f"merchant.{m.status.lower()}",
                "merchant",
                m.id,
                request,
                reason=request.POST.get("reason", ""),
            )
            messages.success(request, f"{m.name} is now {m.status.lower()}")
        return redirect("ops:merchants")
    day = timezone.now() - timezone.timedelta(days=30)
    rows = (
        Merchant.objects.select_related("owner")
        .annotate(
            vol=Sum(
                "payments__amount",
                filter=Q(payments__status="SUCCEEDED", payments__livemode=True, payments__paid_at__gte=day),
            ),
            n=Count(
                "payments", filter=Q(payments__status="SUCCEEDED", payments__livemode=True, payments__paid_at__gte=day)
            ),
        )
        .order_by("-created_at")[:200]
    )
    return page(request, "merchants.html", "merchants", rows=rows)


@staff_page
def audit_log(request: HttpRequest) -> HttpResponse:
    rows = AuditLog.objects.select_related("actor").order_by("-created_at")
    if q := request.GET.get("q", "").strip():
        rows = rows.filter(Q(action__icontains=q) | Q(target_id__icontains=q) | Q(actor__handle__icontains=q))
    return page(request, "audit.html", "audit", rows=rows[:300], q=q)


@staff_page
def disputes(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        _act(request, lambda: disputes_svc.decide(request.user, request.POST.get("id"), request.POST.get("outcome", ""),
                                                  request.POST.get("note", "")), "Decision recorded")
        return redirect("ops:disputes")
    tab = request.GET.get("tab", "review")
    qs = Dispute.objects.select_related("payment", "merchant", "customer")
    if tab == "review":
        qs = qs.filter(status=Dispute.Status.UNDER_REVIEW).order_by("responded_at")
    elif tab == "waiting":
        qs = qs.filter(status=Dispute.Status.NEEDS_RESPONSE).order_by("respond_by")
    else:
        qs = qs.exclude(status__in=Dispute.OPEN).order_by("-resolved_at")
    losses = Dispute.objects.aggregate(v=Sum("platform_loss"))["v"] or 0
    return page(request, "disputes.html", "disputes", rows=qs[:100], tab=tab, losses=losses)


@staff_page
def bill_payments(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        if request.POST.get("action") == "reconcile":
            counts = bills.reconcile_pending(min_age_seconds=0)
            messages.success(request, f"Asked the provider: {counts['succeeded']} succeeded, {counts['refunded']} "
                                      f"refunded, {counts['pending']} still pending")
        else:
            _act(request, lambda: bills.staff_refund(request.user, request.POST.get("id"),
                                                     request.POST.get("reason", "")), "Refunded to the customer")
        return redirect("ops:bills")
    pending = BillPayment.objects.filter(status=BillPayment.Status.PENDING).select_related("user").order_by(
        "created_at")[:200]
    stuck_ids = set(bills.needs_review().values_list("id", flat=True))
    recent = BillPayment.objects.exclude(status=BillPayment.Status.PENDING).select_related("user").order_by(
        "-created_at")[:50]
    return page(request, "bills.html", "bills", pending=pending, stuck_ids=stuck_ids, recent=recent,
                provider=bills.adapter().name)


@staff_page
def outside_payments(request: HttpRequest) -> HttpResponse:
    """telebirr, M-PESA and card: how each is doing, and money that came in twice or short and has to go back."""
    if request.method == "POST":
        pk = request.POST.get("id")
        if request.POST.get("action") == "returned":
            _act(request, lambda: outside.staff_returned(request.user, pk, request.POST.get("proof", "")),
                 "Marked as given back")
        else:
            _act(request, lambda: outside.staff_try_again(request.user, pk), "The money is on its way back")
        return redirect("ops:outside")
    rows = PaymentAttempt.objects.select_related("payment__merchant", "user")
    day = {(r["method"], r["status"]): r["n"] for r in PaymentAttempt.objects.filter(
        created_at__gte=timezone.now() - timezone.timedelta(hours=24)).values("method", "status").annotate(n=Count("id"))}
    ways = []
    for code, m in catalog.METHODS.items():
        paid, failed = day.get((code, "PAID"), 0), day.get((code, "FAILED"), 0)
        ways.append({"name": m.name, "mode": catalog.mode(code), "paid": paid, "waiting": day.get((code, "WAITING"), 0),
                     "share": round(100 * paid / (paid + failed)) if paid + failed else None})
    late = rows.filter(status="WAITING", created_at__lte=timezone.now() - timezone.timedelta(minutes=30))
    return page(request, "outside.html", "outside", ways=ways, stuck=outside.stuck().select_related("payment__merchant", "user"),
                late=late.order_by("created_at")[:50], recent=rows.exclude(status="WAITING")[:50])


@staff_page
def ledger_view(request: HttpRequest) -> HttpResponse:
    return page(request, "ledger.html", "ledger", r=reconcile.run())


@staff_page
def agents(request: HttpRequest) -> HttpResponse:
    from apps.agents import services as agent_svc
    from apps.agents.models import Agent

    if request.method == "POST":
        if request.POST.get("action") == "create":
            _act(request, lambda: agent_svc.create_agent(request.user, request.POST.get("phone", ""),
                                                         request.POST.get("name", ""),
                                                         request.POST.get("location", "")), "Agent created")
        else:
            _act(request, lambda: agent_svc.set_status(request.user, request.POST.get("id"),
                                                       request.POST.get("action") == "activate"), "Agent updated")
        return redirect("ops:agents")
    rows = [(a, agent_svc.agent_out(a)) for a in Agent.objects.select_related("user").order_by("-created_at")[:200]]
    return page(request, "agents.html", "agents", rows=rows)
