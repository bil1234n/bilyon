"""Merchant web dashboard (`/dashboard/`), server-rendered like Stripe's.

* **Sign-in**: scan a QR code with the app and confirm there (nothing secret is typed in the browser), or phone
  number -> SMS code -> PIN -> authenticator code if that's turned on. The session is a cookie (HttpOnly, Secure in
  production, 8 h, 30 min idle, CSRF-protected forms) that dies when the PIN changes or the account is frozen.
* **Test / live** toggle in the top bar: every page and action works on one mode's data. Test mode never moves
  money; payouts are live-only.
* Everything a business needs: overview with KPIs and a chart, payments (search, filters, CSV export, detail
  timeline, refunds, cancel), customers, payouts, payment links, invoices, subscriptions, developers (API keys,
  webhooks, deliveries, request log, events) and business settings.
"""

from __future__ import annotations

import base64
import csv
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta
from functools import wraps
from typing import Any

import segno
from django.conf import settings as django_settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.db.models import Q, Sum
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from apps.accounts import phone as phone_svc
from apps.accounts import security, totp, weblogin
from apps.accounts.models import OtpChallenge, SecurityEvent, User
from apps.core.currency import MINOR_UNITS
from apps.core.errors import BilyonError
from apps.disputes import services as dispute_svc
from apps.disputes.models import Dispute
from apps.ledger.models import AccountKind, Posting
from apps.merchants import partners, services, team, webhooks
from apps.merchants.models import (
    ApiKey,
    ApiRequestLog,
    Merchant,
    MerchantMember,
    Payment,
    Refund,
    TeamActivity,
    WebhookDelivery,
    WebhookEndpoint,
    WebhookEvent,
)
from apps.methods.catalog import METHODS, fee_bps, mode

METHOD_NAMES = {"bilyon": "Bilyon", **{c: x.name for c, x in METHODS.items()}}
CHANNELS = {"CHECKOUT": "Checkout page or QR", "PUSH": "Request on their phone", "BUY_GOODS": "Till number",
            "LINK": "Payment link", "INVOICE": "Invoice", "SUBSCRIPTION": "Subscription", "TOUCH": "Two phones touching",
            "GUEST": "On your phone"}
HAPPENED = {"payment.authorized": "Money set aside", "payment.succeeded": "Paid", "payment.failed": "Declined",
            "payment.cancelled": "Cancelled", "payment.expired": "Expired", "refund.succeeded": "Refunded",
            "refund.failed": "Refund came back", "dispute.created": "Disputed by the customer",
            "dispute.updated": "Dispute updated", "dispute.closed": "Dispute closed", "invoice.paid": "Invoice paid"}
SESSION_HOURS = 8
IDLE_MINUTES = 30
PAGE = 25
NAV = [
    ("overview", "Home"),
    ("payments", "Payments"),
    ("customers", "Customers"),
    ("links", "Payment links"),
    ("invoices", "Invoices"),
    ("subscriptions", "Subscriptions"),
    ("disputes", "Disputes"),
    ("payouts", "Payouts"),
    ("bulk", "Pay people"),
    ("partners", "Partners"),
    ("developers", "Developers"),
    ("team", "Team"),
    ("settings", "Settings"),
]

# view -> (permission to open it, permission for its POST actions). Roles: apps/merchants/team.py
ACCESS: dict[str, tuple[str, str | None]] = {
    "overview": ("view", None),
    "payments": ("view", None),
    "payments_csv": ("view", None),
    "payment_detail": ("view", "refund"),
    "new_payment": ("billing", "billing"),
    "customers": ("view", None),
    "links": ("view", "billing"),
    "invoices": ("view", "billing"),
    "subscriptions": ("view", "billing"),
    "disputes": ("view", None),
    "dispute_detail": ("view", "disputes"),
    "payouts": ("payouts", "payouts"),
    "bulk_view": ("payouts", "payouts"),
    "bulk_detail": ("payouts", "payouts"),
    "bulk_example": ("payouts", None),
    "partners_view": ("settings", "settings"),
    "counter_card": ("view", None),
    "developers": ("developers", "developers"),
    "team_view": ("view", None),  # everyone can see who's on the team and leave it; changes need "team"
    "settings_view": ("settings", "settings"),
}
NAV_PERM = {"payouts": "payouts", "bulk": "payouts", "partners": "settings", "developers": "developers", "settings": "settings"}


# --- plumbing -----------------------------------------------------------------------------------------------------
def _merchant(request: HttpRequest) -> Merchant | None:
    """The business this session is working on: the one picked in the switcher, else the user's own, else the
    first business they're a teammate of."""
    biz = team.businesses_for(request.user)
    if not biz:
        return None
    want = request.session.get("merchant_id")
    for m, role in biz:
        if str(m.id) == want:
            request.role = role  # type: ignore[attr-defined]
            return m
    request.role = biz[0][1]  # type: ignore[attr-defined]
    return biz[0][0]


def merchant_page(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Signed-in owner or teammate of a business, with the role's permissions; otherwise login or onboarding."""
    need_view, need_post = ACCESS.get(view.__name__, ("view", None))

    @wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not request.user.is_authenticated or _idle(request):
            return redirect(f"{reverse('dash:login')}?next={request.path}")
        m = _merchant(request)
        if m is None:
            return redirect("dash:onboarding")
        request.merchant = m  # type: ignore[attr-defined]
        request.livemode = request.session.get("livemode", True)  # type: ignore[attr-defined]
        role = request.role  # type: ignore[attr-defined]
        if not team.can(role, need_view):
            messages.error(request, f"Your role ({team.ROLE_LABELS[role]}) can't open that page.")
            return redirect("dash:overview")
        if request.method == "POST" and need_post and not team.can(role, need_post):
            messages.error(request, "Your role doesn't allow this. Ask the business owner or an administrator.")
            return redirect(request.get_full_path())
        return view(request, *args, **kwargs)

    return wrapped


def page(request: HttpRequest, template: str, section: str, **ctx: Any) -> HttpResponse:
    m: Merchant = request.merchant  # type: ignore[attr-defined]
    return render(
        request,
        f"dashboard/{template}",
        {
            "m": m,
            "livemode": request.livemode,
            "nav": [(k, v) for k, v in NAV if team.can(request.role, NAV_PERM.get(k, "view"))],  # type: ignore[attr-defined]
            "section": section,
            "user": request.user,
            "role": request.role,  # type: ignore[attr-defined]
            "role_label": team.ROLE_LABELS[request.role],  # type: ignore[attr-defined]
            "perm": {p: team.can(request.role, p) for p in team.PERMISSIONS},  # type: ignore[attr-defined]
            "businesses": team.businesses_for(request.user),
            "open_disputes": Dispute.objects.filter(merchant=m, status=Dispute.Status.NEEDS_RESPONSE).count(),
            **ctx,
        },
    )


def _act(request: HttpRequest, fn: Callable[[], Any], ok: str | None = None, detail: str = "") -> bool:
    """Run a dashboard action; turn API errors into a red banner instead of a 500. Successful actions go into
    the business's team activity log with who did them."""
    try:
        fn()
    except BilyonError as exc:
        messages.error(request, exc.message)
        return False
    if ok:
        messages.success(request, ok)
        m = getattr(request, "merchant", None)
        if m is not None:
            mode = "" if getattr(request, "livemode", True) else " (test)"
            team.log(m, request.user, request.resolver_match.url_name if request.resolver_match else "action",
                     f"{ok}{': ' + detail if detail else ''}{mode}")
    return True


def _int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _minor(raw: str, currency: str) -> int:
    from decimal import Decimal, InvalidOperation

    from apps.core.currency import MINOR_UNITS

    try:
        d = Decimal(raw.replace(",", "").strip())
    except InvalidOperation as exc:
        raise BilyonError("Enter a valid amount", code="INVALID_AMOUNT") from exc
    exp = MINOR_UNITS.get(currency.upper(), 2)
    v = d * (10**exp)
    if v != v.to_integral_value() or v <= 0:
        raise BilyonError(f"Enter a positive amount with at most {exp} decimals", code="INVALID_AMOUNT")
    return int(v)


# --- sign-in ------------------------------------------------------------------------------------------------------
def _safe_next(request: HttpRequest, value: str | None) -> str:
    """Only paths on this site: a crafted ?next= must not send people somewhere else after signing in."""
    ok = value and value.startswith("/") and url_has_allowed_host_and_scheme(
        value, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    return value if ok and value else reverse("dash:overview")


def _finish_login(request: HttpRequest, user: User, method: str) -> None:
    for k in ("dash_login", "web_login"):
        request.session.pop(k, None)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")  # also rotates the session id
    request.session.set_expiry(SESSION_HOURS * 3600)
    request.session["seen"] = int(time.time())
    security.record(user, "LOGIN", request, method=method)


def _idle(request: HttpRequest) -> bool:
    """Sign out browsers left open. Returns True if this one just was."""
    now = int(time.time())
    seen = request.session.get("seen", now)
    if now - seen > IDLE_MINUTES * 60:
        logout(request)
        return True
    if now - seen > 60:
        request.session["seen"] = now
    return False


def _start_web_login(request: HttpRequest) -> dict[str, Any]:
    row, secret = weblogin.begin(request)
    request.session["web_login"] = {"id": str(row.id), "secret": secret, "next": request.GET.get("next", "")}
    qr = segno.make(f"bilyon://web-login/{row.id}", error="m").svg_inline(
        scale=5, border=0, dark="#0C3A2B", omitsize=True)
    return {"qr": qr, "number": row.number}


def login_view(request: HttpRequest) -> HttpResponse:
    """phone -> code -> pin -> (authenticator). What has been proved so far lives in the session, so a typo in the PIN
    doesn't cost another SMS."""
    if request.user.is_authenticated:
        return redirect("dash:overview")
    done: dict[str, Any] = request.session.get("dash_login") or {}
    ctx: dict[str, Any] = {}
    step = "phone"
    if request.method == "POST":
        step = request.POST.get("step", "phone")
        try:
            if step == "phone":
                otp = phone_svc.start_otp(request.POST.get("phone", ""), OtpChallenge.Purpose.SIGN_IN, request)
                done = {"otp": otp["otp_id"], "phone": otp["phone"]}
                step, ctx["dev_code"], ctx["test_code"] = "code", otp.get("dev_code"), otp.get("test_code")
            elif step == "code" and done.get("otp"):
                v = phone_svc.verify_otp(uuid.UUID(done["otp"]), request.POST.get("code", ""))
                if not v["account_exists"]:
                    done, step = {}, "phone"
                    raise BilyonError("This number has no Bilyon wallet yet. Open one in the app, then come back.")
                done, step = {"phone": v["phone"], "ticket": v["ticket"]}, "pin"
            elif step == "pin" and done.get("ticket"):
                user = User.objects.get(phone=done["phone"], is_active=True)
                user = phone_svc.check_pin(user.id, request.POST.get("pin", ""), request)
                phone_svc.consume_ticket(done["ticket"], OtpChallenge.Purpose.SIGN_IN)
                if user.totp_enabled_at is None:
                    _finish_login(request, user, "dashboard")
                    return HttpResponseRedirect(_safe_next(request, request.GET.get("next")))
                done, step = {"phone": done["phone"], "user": str(user.id)}, "totp"
            elif step == "totp" and done.get("user"):
                totp.check(done["user"], request.POST.get("code", ""))
                _finish_login(request, User.objects.get(id=done["user"], is_active=True), "dashboard+2fa")
                return HttpResponseRedirect(_safe_next(request, request.GET.get("next")))
            else:
                step = "phone"
        except BilyonError as exc:
            ctx["error"] = exc.message
            if exc.code in {"OTP_EXPIRED", "OTP_INVALID", "OTP_ATTEMPTS_EXCEEDED", "TICKET_USED", "TOKEN_EXPIRED"}:
                step, done = "phone", {}
        request.session["dash_login"] = done
    if step == "phone":
        ctx.update(_start_web_login(request))
    masked = phone_svc.mask_phone(done["phone"]) if done.get("phone") else ""
    return render(request, "dashboard/login.html", {"step": step, "masked": masked, **ctx})


@require_GET
def login_poll(request: HttpRequest) -> JsonResponse:
    """The sign-in page asks this every two seconds whether the phone has approved."""
    w = request.session.get("web_login") or {}
    if not w:
        return JsonResponse({"status": "expired"})
    status, user = weblogin.poll(uuid.UUID(w["id"]), w["secret"])
    if status == "APPROVED" and user is not None:
        _finish_login(request, user, "app")
        return JsonResponse({"status": "approved", "to": _safe_next(request, w.get("next"))})
    return JsonResponse({"status": status.lower()})


def security_view(request: HttpRequest) -> HttpResponse:
    """Two-step sign-in with an authenticator app, for merchants and staff alike."""
    if not request.user.is_authenticated:
        return redirect("dash:login")
    user: User = request.user  # type: ignore[assignment]
    ctx: dict[str, Any] = {"on": user.totp_enabled_at is not None, "staff": user.is_staff,
                           "required": user.is_staff and django_settings.BILYON["STAFF_REQUIRE_2FA"]}
    if request.method == "POST":
        try:
            if request.POST.get("action") == "enable" and not ctx["on"]:
                secret = request.session.get("totp_new", "")
                ctx["backup"] = totp.enable(user, secret, request.POST.get("code", ""), request)
                request.session.pop("totp_new", None)
                ctx["on"] = True
            elif request.POST.get("action") == "disable" and ctx["on"]:
                if ctx["required"]:
                    raise BilyonError("Staff accounts must keep two-step sign-in on")
                totp.disable(user, request.POST.get("code", ""), request)
                return redirect("dash:security")
        except BilyonError as exc:
            ctx["error"] = exc.message
    if not ctx["on"]:
        secret = request.session.setdefault("totp_new", totp.new_secret())
        ctx["secret"] = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
        ctx["qr"] = segno.make(totp.uri(user, secret), error="m").svg_inline(scale=5, border=0, dark="#0C3A2B",
                                                                            omitsize=True)
    ctx["events"] = SecurityEvent.objects.filter(user=user)[:12]
    ctx["back"] = "/ops/" if user.is_staff else reverse("dash:overview")
    return render(request, "dashboard/security.html", ctx)


@require_POST
def logout_view(request: HttpRequest) -> HttpResponse:
    logout(request)
    return redirect("dash:login")


def onboarding(request: HttpRequest) -> HttpResponse:
    if not request.user.is_authenticated:
        return redirect("dash:login")
    if Merchant.objects.filter(owner=request.user).exists() or (
        team.businesses_for(request.user) and request.GET.get("new") != "1"
    ):
        return redirect("dash:overview")
    error = None
    if request.method == "POST":
        try:
            services.create_merchant(request.user, request.POST.get("name", ""), request.POST.get("category", "other"))
            own = Merchant.objects.get(owner=request.user)
            services.create_keys(own, livemode=False)
            request.session["livemode"] = False
            request.session["merchant_id"] = str(own.id)
            messages.success(request, "Your business is ready. You're in test mode: try a payment without real money.")
            return redirect("dash:overview")
        except BilyonError as exc:
            error = exc.message
    return render(request, "dashboard/onboarding.html", {"error": error, "categories": Merchant.Category.choices})


@require_POST
def switch_business(request: HttpRequest, merchant_id: uuid.UUID) -> HttpResponse:
    if request.user.is_authenticated and any(m.id == merchant_id for m, _ in team.businesses_for(request.user)):
        request.session["merchant_id"] = str(merchant_id)
    return redirect("dash:overview")


@require_POST
def set_mode(request: HttpRequest, mode: str) -> HttpResponse:
    request.session["livemode"] = mode == "live"
    return HttpResponseRedirect(_safe_next(request, request.POST.get("back")))


# --- overview -----------------------------------------------------------------------------------------------------
@merchant_page
def overview(request: HttpRequest) -> HttpResponse:
    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    services.expire_due()
    d = services.dashboard(m, live)
    peak = max([x["volume"] for x in d["last_7_days"]] + [1])
    bars = [
        {
            **x,
            "h": max(4, int(x["volume"] / peak * 140)),
            "label": timezone.datetime.fromisoformat(x["date"]).strftime("%a"),
        }
        for x in d["last_7_days"]
    ]
    week = sum(x["volume"] for x in d["last_7_days"])
    count = sum(x["count"] for x in d["last_7_days"])
    recent = services.listing(m, limit=8, livemode=live)
    has_keys = ApiKey.objects.filter(merchant=m, livemode=live, revoked_at__isnull=True).exists()
    has_hooks = WebhookEndpoint.objects.filter(merchant=m, livemode=live).exists()
    failed_hooks = WebhookDelivery.objects.filter(
        event__merchant=m, event__livemode=live, status="FAILED", created_at__gte=timezone.now() - timedelta(days=7)
    ).count()
    return page(
        request,
        "overview.html",
        "overview",
        d=d,
        bars=bars,
        week=week,
        week_count=count,
        avg=(week // count) if count else 0,
        recent=recent,
        has_keys=has_keys,
        has_hooks=has_hooks,
        failed_hooks=failed_hooks,
    )


# --- payments -----------------------------------------------------------------------------------------------------
def _payments_qs(request: HttpRequest) -> Any:
    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    qs = Payment.objects.select_related("customer").filter(merchant=m, livemode=live)
    status = request.GET.get("status", "")
    if status == "refunded":
        qs = qs.filter(amount_refunded__gt=0)
    elif status:
        qs = qs.filter(status=status.upper())
    if q := request.GET.get("q", "").strip():
        qs = qs.filter(
            Q(tx_ref__icontains=q)
            | Q(ref_id__icontains=q)
            | Q(customer__handle__icontains=q)
            | Q(customer__display_name__icontains=q)
            | Q(customer_phone__contains=q)
            | Q(title__icontains=q)
            | Q(payer_label__icontains=q)
        )
    if channel := request.GET.get("channel", ""):
        qs = qs.filter(channel=channel.upper())
    if method := request.GET.get("method", ""):
        qs = qs.filter(method=method, status="SUCCEEDED")
    days = _int(request.GET.get("days"), 0)
    if days:
        qs = qs.filter(created_at__gte=timezone.now() - timedelta(days=days))
    return qs.order_by("-created_at")


@merchant_page
def payments(request: HttpRequest) -> HttpResponse:
    services.expire_due()
    qs = _payments_qs(request)
    p = max(1, _int(request.GET.get("page"), 1))
    total = qs.count()
    rows = list(qs[(p - 1) * PAGE : p * PAGE])
    agg = qs.filter(status="SUCCEEDED").aggregate(v=Sum("amount"), f=Sum("fee"), r=Sum("amount_refunded"))
    params = request.GET.copy()
    params.pop("page", None)
    cur = qs.values_list("currency", flat=True).first() or "ETB"
    return page(
        request,
        "payments.html",
        "payments",
        rows=rows,
        total=total,
        page=p,
        cur=cur,
        pages=max(1, (total + PAGE - 1) // PAGE),
        qs=params.urlencode(),
        f=request.GET,
        agg=agg,
        channels=list(CHANNELS.items()),
        methods=list(METHOD_NAMES.items()),
    )


@merchant_page
def payments_csv(request: HttpRequest) -> StreamingHttpResponse:
    qs = _payments_qs(request)

    class Echo:
        def write(self, value: str) -> str:
            return value

    w = csv.writer(Echo())

    def birr(v: int, currency: str) -> str:
        exp = MINOR_UNITS.get(currency, 2)
        return f"{v / 10**exp:.{exp}f}"

    def safe(text: str) -> str:
        """Names and titles are typed by strangers. A cell that starts like a formula would run in Excel."""
        return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text

    def rows() -> Iterator[str]:
        yield w.writerow(["created_at", "ref_id", "tx_ref", "status", "came_by", "paid_with", "amount", "currency", "fee",
                          "to_partners", "you_keep", "refunded", "customer_handle", "customer_name", "customer_phone",
                          "payer", "for", "paid_at"])
        for x in qs.prefetch_related("shares").iterator(chunk_size=500):
            shared = sum(s.amount for s in x.shares.all())
            yield w.writerow([
                x.created_at.isoformat(), x.ref_id, safe(x.tx_ref), x.status.lower(), x.channel.lower(), x.method,
                birr(x.amount, x.currency), x.currency, birr(x.fee, x.currency), birr(shared, x.currency),
                birr(x.amount - x.fee - shared, x.currency), birr(x.amount_refunded, x.currency),
                x.customer.handle if x.customer else "", safe(x.customer.display_name if x.customer else ""),
                x.customer_phone, safe(x.payer_label), safe(x.title), x.paid_at.isoformat() if x.paid_at else ""])

    mode = "live" if request.livemode else "test"  # type: ignore[attr-defined]
    resp = StreamingHttpResponse(rows(), content_type="text/csv")
    resp["Content-Disposition"] = f'attachment; filename="bilyon-payments-{mode}-{timezone.now():%Y%m%d}.csv"'
    return resp


@merchant_page
def payment_detail(request: HttpRequest, payment_id: uuid.UUID) -> HttpResponse:
    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    pay = Payment.objects.select_related("customer").filter(merchant=m, id=payment_id).first()
    if pay is None:
        messages.error(request, "Payment not found")
        return redirect("dash:payments")
    if pay.livemode != live:
        request.session["livemode"] = pay.livemode
        request.livemode = pay.livemode  # type: ignore[attr-defined]
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "refund":
            amt = request.POST.get("amount", "").strip()
            _act(
                request,
                lambda: services.refund(
                    m,
                    pay.tx_ref,
                    _minor(amt, pay.currency) if amt else None,
                    request.POST.get("reason", ""),
                    pay.livemode,
                ),
                "Refund sent",
                pay.ref_id,
            )
        elif action == "capture":
            amt = request.POST.get("amount", "").strip()
            _act(request, lambda: services.capture(m, pay.tx_ref, _minor(amt, pay.currency) if amt else None, pay.livemode),
                 "Charged", pay.ref_id)
        elif action == "cancel":
            held = pay.status == "AUTHORIZED"
            _act(request, lambda: services.cancel(m, pay.tx_ref, pay.livemode),
                 "Released. The customer has their money back" if held else "Payment cancelled", pay.ref_id)
        elif action == "simulate" and not pay.livemode:
            _act(request, lambda: services.simulate(pay.id, request.POST.get("outcome", "success")), "Simulated")
        return redirect("dash:payment", payment_id=pay.id)
    events = list(WebhookEvent.objects.filter(merchant=m, payload__data__id=str(pay.id)).order_by("created_at"))
    events += list(
        WebhookEvent.objects.filter(merchant=m, payload__data__payment_id=str(pay.id)).order_by("created_at")
    )
    events.sort(key=lambda e: e.created_at)
    deliveries = WebhookDelivery.objects.filter(event__in=events).order_by("-created_at")
    timeline = [{"at": pay.created_at, "title": "Created", "sub": CHANNELS.get(pay.channel, "")}]
    timeline += [{"at": e.created_at, "title": HAPPENED.get(e.type, e.type), "sub": e.type} for e in events]
    timeline += [{"at": a.finished_at or a.created_at, "sub": a.reason,
                  "title": f"{METHOD_NAMES[a.method]}: " + {"WAITING": "started", "PAID": "paid", "FAILED": "didn't go through",
                                                             "SURPLUS": "being sent back", "RETURNED": "sent back"}[a.status]}
                 for a in pay.attempts.all()]
    timeline.sort(key=lambda x: x["at"])
    return page(
        request,
        "payment_detail.html",
        "payments",
        p=pay,
        refunds=pay.refunds.order_by("-created_at"),
        timeline=timeline,
        deliveries=deliveries,
        shares=pay.shares.filter(amount__gt=0).select_related("partner__business"),
        net=pay.amount - pay.fee - sum(s.amount for s in pay.shares.all()),
        fee_bps=fee_bps(pay.method, m), paid_with=METHOD_NAMES[pay.method], came_by=CHANNELS.get(pay.channel, ""),
        refundable=pay.amount - pay.amount_refunded if pay.status == "SUCCEEDED" else 0,
    )


@merchant_page
def new_payment(request: HttpRequest) -> HttpResponse:
    """Create a checkout from the dashboard (share the link, or push it to a phone)."""
    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    if request.method == "POST":
        cur = request.POST.get("currency", "ETB").upper()
        try:
            p = services.initialize(
                m,
                amount=_minor(request.POST.get("amount", ""), cur),
                currency=cur,
                title=request.POST.get("title", ""),
                description=request.POST.get("description", ""),
                livemode=live,
                capture_method="manual" if request.POST.get("later") else "automatic",
                ttl_seconds=7 * 86400 if not request.POST.get("phone", "").strip() else None,
            )
            phone = request.POST.get("phone", "").strip()
            if phone:
                services.push(m, p.tx_ref, phone, live)
                messages.success(request, "Payment sent to the customer's phone")
            else:
                messages.success(request, "Checkout created. Share its link with your customer.")
            return redirect("dash:payment", payment_id=p.id)
        except BilyonError as exc:
            messages.error(request, exc.message)
    return page(request, "new_payment.html", "payments")


# --- customers ----------------------------------------------------------------------------------------------------
@merchant_page
def customers(request: HttpRequest) -> HttpResponse:
    rows = services.customers(request.merchant, request.livemode, request.GET.get("q"))  # type: ignore[attr-defined]
    return page(request, "customers.html", "customers", rows=rows, q=request.GET.get("q", ""))


# --- payouts ------------------------------------------------------------------------------------------------------
@merchant_page
def payouts(request: HttpRequest) -> HttpResponse:
    """Balance, instant payout to the owner's wallet, bank payouts (verified accounts, schedule), history."""
    from apps.settlements import services as settle
    from apps.settlements.models import BankPayout

    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    if request.method == "POST":
        a = request.POST.get("action", "wallet")
        if not live:
            messages.error(request, "Payouts move real money, so they're only available in live mode.")
        elif a == "wallet":
            cur = request.POST.get("currency", "ETB").upper()
            _act(request, lambda: services.payout(m, _minor(request.POST.get("amount", ""), cur), cur,
                                                  request.POST.get("key") or uuid.uuid4().hex),
                 "Payout sent to the owner's wallet")
        elif a == "bank":
            _act(request, lambda: settle.create_payout(
                m, _minor(request.POST.get("amount", ""), "ETB"), request.POST.get("account") or None, request.user,
                request.POST.get("key") or uuid.uuid4().hex), "Bank payout on its way")
        elif a == "add_account":
            _act(request, lambda: settle.add_account(m, request.user, request.POST.get("bank", ""),
                                                     request.POST.get("account_number", "")), "Bank account added")
        elif a == "default":
            _act(request, lambda: settle.set_default(m, request.POST.get("id")), "Default payout account updated")
        elif a == "remove":
            _act(request, lambda: settle.remove_account(m, request.POST.get("id")), "Bank account removed")
        elif a == "schedule":
            _act(request, lambda: settle.set_schedule(m, request.POST.get("interval", "MANUAL"),
                                                      _int(request.POST.get("weekday")),
                                                      _minor(request.POST.get("minimum") or "1000", "ETB")),
                 "Payout schedule saved")
        return redirect("dash:payouts")
    d = services.dashboard(m, live)
    wallet_history = (
        Posting.objects.select_related("entry", "account")
        .filter(account__owner=m.owner, account__kind=AccountKind.MERCHANT_BALANCE, entry__kind="MERCHANT_PAYOUT")
        .order_by("-entry__created_at")[:25]
        if live else []
    )
    sched = settle.schedule_of(m)
    return page(request, "payouts.html", "payouts", balances=d["balances"], wallet_history=wallet_history,
                minimum_major=f"{sched.minimum_amount / 100:.2f}",
                bank_payouts=BankPayout.objects.filter(merchant=m).order_by("-created_at")[:50] if live else [],
                accounts=settle.accounts(m), banks=settle.banks(), schedule=sched,
                intervals=settle.PayoutSchedule.Interval.choices, fee=settle.fee(), key=uuid.uuid4().hex,
                weekdays=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
                bank_names={b["code"]: b["name"] for b in settle.banks()})


# --- paying many people at once -----------------------------------------------------------------------------------
@merchant_page
def bulk_view(request: HttpRequest) -> HttpResponse:
    """Upload a list; the owner approves it on their phone (apps/settlements/bulk.py)."""
    from apps.settlements import bulk

    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    if request.method == "POST":
        made: list[Any] = []
        up = request.FILES.get("file")

        def make() -> None:
            if not live:
                raise BilyonError("This pays real people, so it only works in live mode", code="LIVE_ONLY")
            raw = up.read(600_000) if up else request.POST.get("text", "").encode()
            made.append(bulk.create(m, request.user, request.POST.get("title", ""), bulk.read_csv(raw)))

        if _act(request, make, "List added", request.POST.get("title", "")):
            return redirect("dash:bulk_detail", batch_id=made[0].id)
        return redirect("dash:bulk")
    rows = [(b, bulk.totals(b)) for b in m.bulk_payouts.select_related("created_by")[:50]] if live else []
    return page(request, "bulk.html", "bulk", rows=rows, fee=bulk.bank_fee(),
                most=django_settings.BILYON["BULK_PAYOUT_MAX_ITEMS"])


@merchant_page
def bulk_example(request: HttpRequest) -> HttpResponse:
    r = HttpResponse("Name,Phone or account,Bank,Amount,Note\r\nHiwot Tadesse,0911223344,Bilyon,4500,December salary\r\n"
                     "Biruk Alemu,1000123456789,Commercial Bank of Ethiopia,6200,December salary\r\n"
                     "Samuel Bekele,0922334455,telebirr,1250.50,Transport\r\n", content_type="text/csv; charset=utf-8")
    r["Content-Disposition"] = 'attachment; filename="bilyon-pay-people.csv"'
    return r


@merchant_page
def bulk_detail(request: HttpRequest, batch_id: uuid.UUID) -> HttpResponse:
    from apps.settlements import bulk

    m = request.merchant  # type: ignore[attr-defined]
    try:
        b = bulk.get(m, batch_id)
    except BilyonError as exc:
        messages.error(request, exc.message)
        return redirect("dash:bulk")
    if request.method == "POST":
        if request.POST.get("action") == "remove":
            _act(request, lambda: bulk.remove_item(m, b.id, _int(request.POST.get("id"))), "Row removed")
        elif request.POST.get("action") == "cancel":
            _act(request, lambda: bulk.cancel(m, b.id), "List thrown away", b.title)
        return redirect("dash:bulk_detail", batch_id=b.id)
    t = bulk.totals(b)
    items = sorted(b.items.all(), key=lambda i: (i.status != "PROBLEM", i.match != "different", i.position))
    return page(request, "bulk_detail.html", "bulk", b=b, t=t, total=t["amount"] + t["fees"], items=items,
                bank_names={i.bank: bulk.bank_name(i.bank) for i in items}, moving=b.status in ("CHECKING", "SENDING"))


# --- partners -----------------------------------------------------------------------------------------------------
@merchant_page
def partners_view(request: HttpRequest) -> HttpResponse:
    m = request.merchant  # type: ignore[attr-defined]
    if request.method == "POST":
        a, pid = request.POST.get("action"), request.POST.get("id")
        if a == "invite":
            def invite() -> None:
                raw, flat = request.POST.get("share", "").strip(), request.POST.get("kind") == "amount"
                try:
                    percent = None if flat else float(raw.rstrip("%"))
                except ValueError:
                    raise BilyonError("Give the share as a number, like 12.5", code="INVALID_SHARE") from None
                partners.invite(m, request.POST.get("code", "").strip(), percent=percent,
                                amount=_minor(raw, "ETB") if flat else None, every_sale=bool(request.POST.get("every")))

            _act(request, invite, "Invitation sent. They answer it in their own dashboard", request.POST.get("code", ""))
        elif a in ("accept", "refuse"):
            _act(request, lambda: partners.answer(m, pid, a == "accept"),
                 "You get a share from now on" if a == "accept" else "Invitation refused")
        elif a == "end":
            _act(request, lambda: partners.end(m, pid), "Partnership ended")
        return redirect("dash:partners")
    return page(request, "partners.html", "partners",
                mine=m.partners.exclude(status="ENDED").select_related("business").order_by("-created_at"),
                theirs=m.partner_of.exclude(status="ENDED").select_related("merchant").order_by("-created_at"),
                active=m.partner_of.filter(status="ACTIVE").select_related("merchant").order_by("-created_at"))


@merchant_page
def counter_card(request: HttpRequest) -> HttpResponse:
    """A card for the shop's counter, with Ethiopia's shared QR code. Print it on A5."""
    from apps.core import ethqr
    from apps.merchants.hosted import qr

    m = request.merchant  # type: ignore[attr-defined]
    return render(request, "dashboard/counter_card.html", {"m": m, "qr": qr(ethqr.build(m))})


# --- developers ---------------------------------------------------------------------------------------------------
@merchant_page
def developers(request: HttpRequest) -> HttpResponse:
    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    if request.method == "POST":
        a = request.POST.get("action")
        if a in ("keys", "roll"):
            try:
                k = services.create_keys(m, revoke_existing=a == "roll", livemode=live)
                request.session["reveal"] = {
                    "title": "Secret key",
                    "value": k["secret"]["key"],
                }
            except BilyonError as exc:
                messages.error(request, exc.message)
        elif a == "revoke":
            ApiKey.objects.filter(merchant=m, id=request.POST.get("id"), revoked_at__isnull=True).update(
                revoked_at=timezone.now()
            )
            messages.success(request, "Key revoked")
        elif a == "webhook":
            try:
                ep = WebhookEndpoint.objects.create(
                    merchant=m,
                    livemode=live,
                    url=webhooks.validate_url(request.POST.get("url", "").strip()),
                    secret=webhooks.new_secret(),
                    events=request.POST.getlist("events"),
                )
                request.session["reveal"] = {"title": "Webhook signing secret", "value": ep.signing_secret}
            except BilyonError as exc:
                messages.error(request, exc.message)
        elif a == "delete_webhook":
            WebhookEndpoint.objects.filter(merchant=m, id=request.POST.get("id")).delete()
            messages.success(request, "Webhook deleted")
        elif a == "test_webhook":
            ep = WebhookEndpoint.objects.filter(merchant=m, id=request.POST.get("id")).first()
            if ep:
                ev = webhooks.emit(m, "test.ping", {"message": "Hello from Bilyon"}, livemode=ep.livemode)
                ev.deliveries.exclude(endpoint=ep).delete()
                webhooks.deliver_due()
                d = ev.deliveries.first()
                (messages.success if d and d.status == "SUCCEEDED" else messages.error)(
                    request,
                    f"Test ping: {d.status.lower() if d else 'not sent'}"
                    f"{f' (HTTP {d.last_status_code})' if d and d.last_status_code else ''}"
                    f"{f': {d.last_error}' if d and d.last_error else ''}",
                )
        elif a in ("add_site", "remove_site"):
            _act(request, lambda: services.set_origin(m, request.POST.get("origin", ""), a == "add_site"),
                 "Website added" if a == "add_site" else "Website removed", request.POST.get("origin", ""))
        elif a == "retry":
            d = WebhookDelivery.objects.filter(event__merchant=m, id=_int(request.POST.get("id"))).first()
            if d:
                webhooks.retry(d)
                webhooks.deliver_due()
                messages.success(request, "Delivery retried")
        return redirect(f"{reverse('dash:developers')}?tab={request.GET.get('tab', 'keys')}")
    tab = request.GET.get("tab", "keys")
    return page(
        request,
        "developers.html",
        "developers",
        tab=tab,
        reveal=request.session.pop("reveal", None),
        keys=ApiKey.objects.filter(merchant=m, livemode=live, revoked_at__isnull=True).order_by("kind"),
        hooks=WebhookEndpoint.objects.filter(merchant=m, livemode=live).order_by("-created_at"),
        event_types=webhooks.EVENT_TYPES,
        deliveries=WebhookDelivery.objects.select_related("event")
        .filter(event__merchant=m, event__livemode=live)
        .order_by("-created_at")[:50],
        logs=ApiRequestLog.objects.filter(merchant=m, livemode=live).order_by("-created_at")[:50],
        events=WebhookEvent.objects.filter(merchant=m, livemode=live).order_by("-created_at")[:50],
        base_url=request.build_absolute_uri("/").rstrip("/"),
    )


# --- settings -----------------------------------------------------------------------------------------------------
@merchant_page
def settings_view(request: HttpRequest) -> HttpResponse:
    from apps.compliance import services as compliance

    m: Merchant = request.merchant  # type: ignore[attr-defined]
    if request.method == "POST" and request.POST.get("action") == "check":
        photo = request.FILES.get("document")
        too_big = photo is None or photo.size > compliance.MAX_DOC_BYTES
        _act(request, lambda: compliance.submit_business(
            request.user, m, legal_name=request.POST.get("legal_name", ""), tax_id=request.POST.get("tax_id", ""),
            licence_number=request.POST.get("licence_number", ""),
            document_base64="" if too_big else base64.b64encode(photo.read()).decode(), request=request),
            "Sent. We'll let you know as soon as it's checked.")
        return redirect("/dashboard/settings#check")
    if request.method == "POST" and request.POST.get("action") == "ways":
        wanted = request.POST.getlist("ways")
        m.methods_off = [c for c in METHODS if c not in wanted]
        m.save(update_fields=["methods_off"])
        _act(request, lambda: None, "Ways to pay saved")
        return redirect("/dashboard/settings#ways")
    if request.method == "POST":
        fields = ("name", "brand_color", "category", "support_phone", "support_email", "website",
                  "statement_descriptor")
        _act(request, lambda: services.update_profile(m, {k: request.POST[k] for k in fields if k in request.POST}),
             "Settings saved")
        return redirect("dash:settings")
    refunds = Refund.objects.filter(payment__merchant=m).count()
    return page(request, "settings.html", "settings", categories=Merchant.Category.choices, refunds=refunds,
                check=compliance.business_check_out(m), is_owner=m.owner_id == request.user.id,
                ways=[{"code": c, "name": x.name, "bps": fee_bps(c, m), "on": c not in m.methods_off,
                       "state": mode(c)} for c, x in METHODS.items()])


# --- payment links, invoices, subscriptions ----------------------------------------------------------------------
@merchant_page
def links(request: HttpRequest) -> HttpResponse:
    from apps.billing import services as billing
    from apps.billing.models import PaymentLink

    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    if request.method == "POST":
        if request.POST.get("action") == "toggle":
            link = PaymentLink.objects.filter(merchant=m, id=request.POST.get("id")).first()
            if link:
                link.active = not link.active
                link.save(update_fields=["active"])
        else:
            cur = request.POST.get("currency", "ETB").upper()
            amt = request.POST.get("amount", "").strip()
            mx = request.POST.get("max_payments", "").strip()
            _act(
                request,
                lambda: billing.create_link(
                    m,
                    title=request.POST.get("title", ""),
                    currency=cur,
                    amount=_minor(amt, cur) if amt else None,
                    description=request.POST.get("description", ""),
                    max_payments=int(mx) if mx else None,
                    livemode=live,
                ),
                "Payment link created",
            )
        return redirect("dash:links")
    rows = PaymentLink.objects.filter(merchant=m, livemode=live).order_by("-created_at")
    return page(request, "links.html", "links", rows=[billing.link_out(x) for x in rows])


@merchant_page
def invoices(request: HttpRequest) -> HttpResponse:
    from datetime import date

    from apps.billing import services as billing
    from apps.billing.models import Invoice

    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    if request.method == "POST":
        action = request.POST.get("action")
        inv = Invoice.objects.filter(merchant=m, id=request.POST.get("id")).first() if request.POST.get("id") else None
        if action == "send" and inv:
            _act(request, lambda: billing.send_invoice(inv), f"Invoice {inv.number} sent")
        elif action in ("void", "uncollectible") and inv:
            _act(request, lambda: billing.void_invoice(inv, uncollectible=action == "uncollectible"), "Invoice updated")
        elif action == "create":
            cur = request.POST.get("currency", "ETB").upper()

            def make() -> None:
                items = []
                for d, q, u in zip(
                    request.POST.getlist("item_desc"),
                    request.POST.getlist("item_qty"),
                    request.POST.getlist("item_price"),
                    strict=False,
                ):
                    if d.strip() or u.strip():
                        items.append({"description": d, "quantity": _int(q, 1), "unit_amount": _minor(u, cur)})
                due = request.POST.get("due_date", "")
                billing.create_invoice(
                    m,
                    customer_name=request.POST.get("customer_name", ""),
                    customer_phone=request.POST.get("customer_phone", ""),
                    customer_email=request.POST.get("customer_email", ""),
                    currency=cur,
                    items=items,
                    due_date=date.fromisoformat(due) if due else timezone.localdate() + timedelta(days=14),
                    memo=request.POST.get("memo", ""),
                    tax_bps=int(float(request.POST.get("tax", "0") or 0) * 100),
                    livemode=live,
                    send=request.POST.get("send") == "1",
                )

            _act(request, make, "Invoice created")
        return redirect("dash:invoices")
    status = request.GET.get("status", "")
    rows = Invoice.objects.filter(merchant=m, livemode=live)
    if status == "overdue":
        rows = rows.filter(status="OPEN", due_date__lt=timezone.localdate())
    elif status:
        rows = rows.filter(status=status.upper())
    rows = rows.order_by("-created_at")[:200]
    outstanding = Invoice.objects.filter(merchant=m, livemode=live, status="OPEN").aggregate(v=Sum("total"))["v"] or 0
    return page(
        request,
        "invoices.html",
        "invoices",
        rows=[billing.invoice_out(x) for x in rows],
        status=status,
        outstanding=outstanding,
        default_due=(timezone.localdate() + timedelta(days=14)).isoformat(),
    )


@merchant_page
def subscriptions(request: HttpRequest) -> HttpResponse:
    from apps.billing import services as billing
    from apps.billing.models import Plan, Subscription

    m, live = request.merchant, request.livemode  # type: ignore[attr-defined]
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "plan":
            cur = request.POST.get("currency", "ETB").upper()
            _act(
                request,
                lambda: billing.create_plan(
                    m,
                    name=request.POST.get("name", ""),
                    amount=_minor(request.POST.get("amount", ""), cur),
                    currency=cur,
                    interval=request.POST.get("interval", "month"),
                    interval_count=_int(request.POST.get("interval_count"), 1),
                    trial_days=_int(request.POST.get("trial_days"), 0),
                    description=request.POST.get("description", ""),
                    livemode=live,
                ),
                "Plan created",
            )
        elif action == "archive":
            Plan.objects.filter(merchant=m, id=request.POST.get("id")).update(active=False)
            messages.success(request, "Plan archived. Existing subscribers keep renewing until they cancel.")
        elif action == "cancel":
            sub = Subscription.objects.filter(plan__merchant=m, id=request.POST.get("id")).first()
            if sub:
                _act(
                    request,
                    lambda: billing.cancel(sub, immediately=request.POST.get("now") == "1", reason="merchant"),
                    "Subscription updated",
                )
        return redirect("dash:subscriptions")
    plans = Plan.objects.filter(merchant=m, livemode=live).order_by("-active", "-created_at")
    subs = (
        Subscription.objects.select_related("plan", "customer")
        .filter(plan__merchant=m, plan__livemode=live)
        .order_by("-created_at")[:200]
    )
    mrr: dict[str, int] = {}
    for s in subs:
        if s.status in ("ACTIVE", "PAST_DUE"):
            per_month = {"day": 30, "week": 4, "month": 1, "year": 1 / 12}[s.plan.interval] / s.plan.interval_count
            mrr[s.plan.currency] = mrr.get(s.plan.currency, 0) + int(s.plan.amount * per_month)
    return page(
        request,
        "subscriptions.html",
        "subscriptions",
        plans=[billing.plan_out(p) for p in plans],
        subs=subs,
        mrr=mrr,
        active=sum(1 for s in subs if s.status == "ACTIVE"),
        past_due=sum(1 for s in subs if s.status == "PAST_DUE"),
    )


# --- disputes -------------------------------------------------------------------------------------------------------
@merchant_page
def disputes(request: HttpRequest) -> HttpResponse:
    m = request.merchant  # type: ignore[attr-defined]
    tab = request.GET.get("status", "open")
    qs = Dispute.objects.filter(merchant=m).select_related("payment", "customer").order_by("respond_by")
    qs = qs.filter(status__in=Dispute.OPEN) if tab == "open" else qs.exclude(status__in=Dispute.OPEN).order_by(
        "-resolved_at")
    stats = {
        "open": Dispute.objects.filter(merchant=m, status__in=Dispute.OPEN).count(),
        "held": Dispute.objects.filter(merchant=m, status__in=Dispute.OPEN).aggregate(v=Sum("held_amount"))["v"]
        or 0,
        "won": Dispute.objects.filter(merchant=m, status=Dispute.Status.WON).count(),
        "lost": Dispute.objects.filter(merchant=m, status=Dispute.Status.LOST).count(),
    }
    return page(request, "disputes.html", "disputes", rows=qs[:100], tab=tab, stats=stats, now=timezone.now(),
                respond_days=django_settings.BILYON["DISPUTE_RESPONSE_DAYS"])


@merchant_page
def dispute_detail(request: HttpRequest, dispute_id: uuid.UUID) -> HttpResponse:
    m = request.merchant  # type: ignore[attr-defined]
    d = Dispute.objects.select_related("payment", "customer").filter(merchant=m, id=dispute_id).first()
    if d is None:
        messages.error(request, "Dispute not found")
        return redirect("dash:disputes")
    if request.method == "POST":
        if request.POST.get("action") == "accept":
            _act(request, lambda: dispute_svc.accept(m, d.id), "Dispute accepted: the customer was refunded", d.number)
        else:
            ev = {k: request.POST.get(k, "") for k in dispute_svc.EVIDENCE_FIELDS}
            _act(request, lambda: dispute_svc.respond(m, d.id, request.POST.get("response", ""), ev),
                 "Response sent. Bilyon will review both sides.", d.number)
        return redirect("dash:dispute", dispute_id=d.id)
    return page(request, "dispute_detail.html", "disputes", d=d, data=dispute_svc.out(d),
                evidence_fields=[(k, k.replace("_", " ").capitalize()) for k in dispute_svc.EVIDENCE_FIELDS])


# --- team -----------------------------------------------------------------------------------------------------------
@merchant_page
def team_view(request: HttpRequest) -> HttpResponse:
    m, role = request.merchant, request.role  # type: ignore[attr-defined]
    if request.method == "POST":
        a = request.POST.get("action")
        if a == "invite":
            _act(request, lambda: team.invite(m, request.user, role, request.POST.get("phone", ""),
                                              request.POST.get("role", "")), "Teammate added")
        elif a == "role":
            _act(request, lambda: team.change_role(m, request.user, role, request.POST.get("member"),
                                                   request.POST.get("role", "")), "Role updated")
        elif a == "remove":
            leaving = MerchantMember.objects.filter(merchant=m, id=request.POST.get("member"),
                                                    user=request.user).exists()
            if _act(request, lambda: team.remove(m, request.user, role, request.POST.get("member")),
                    "You left the team" if leaving else "Teammate removed") and leaving:
                request.session.pop("merchant_id", None)
                return redirect("dash:overview")
        return redirect("dash:team")
    members = MerchantMember.objects.filter(merchant=m).select_related("user").order_by("created_at")
    return page(request, "team.html", "team", owner=m.owner, members=members,
                roles=[(k, team.ROLE_LABELS[k], team.ROLE_SUMMARY[k]) for k in team.Role.values],
                owner_summary=team.ROLE_SUMMARY[team.OWNER],
                activity=TeamActivity.objects.filter(merchant=m).select_related("actor")[:50])
