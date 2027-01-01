"""Payment links, invoices and subscriptions. Every collection ends in an ordinary merchant `Payment`, so fees,
refunds, webhooks, the dashboard and the customer's receipt all work the same way for every product.

* **Payment link**: a reusable URL / QR (`/l/<slug>`, `bilyon://link/<slug>`) with a fixed or customer-chosen
  amount and an optional cap on how many times it can be paid. Each visit makes a fresh short-lived checkout.
* **Invoice**: numbered per business (INV-0001), line items, optional VAT, due date. Sending it texts the customer a
  link and, if their number has a Bilyon wallet, puts it in their app. Paying marks it PAID atomically.
* **Subscription**: the customer approves a *mandate* once with their PIN ("let Abebe Gym charge 500 ETB every
  month"). Bilyon then charges each period automatically. A failed renewal makes it PAST_DUE and retries after
  1, 3 and 5 days (dunning) before cancelling. Customers can cancel any time in the app.
"""

from __future__ import annotations

import secrets
import string
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.billing.models import Invoice, PaymentLink, Plan, Subscription
from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound
from apps.events.publisher import publish
from apps.merchants import services as merchants
from apps.merchants import webhooks
from apps.merchants.models import Merchant, Payment

DUNNING_DAYS = [1, 3, 5]
_SLUG = string.ascii_letters + string.digits


def _base() -> str:
    return settings.BILYON["CHECKOUT_BASE_URL"].rsplit("/checkout", 1)[0].rstrip("/")


# --- payment links ------------------------------------------------------------------------------------------------
def create_link(
    m: Merchant,
    *,
    title: str,
    currency: str,
    amount: int | None = None,
    min_amount: int | None = None,
    description: str = "",
    max_payments: int | None = None,
    success_message: str = "",
    livemode: bool = True,
) -> PaymentLink:
    title = title.strip()
    if not 1 <= len(title) <= 80:
        raise BilyonError("Title must be 1-80 characters", code="INVALID_TITLE")
    if amount is not None and amount <= 0:
        raise BilyonError("Amount must be positive", code="INVALID_AMOUNT")
    for _ in range(10):
        try:
            with transaction.atomic():
                return PaymentLink.objects.create(
                    merchant=m,
                    livemode=livemode,
                    slug="".join(secrets.choice(_SLUG) for _ in range(10)),
                    title=title,
                    description=description[:240],
                    amount=amount,
                    min_amount=min_amount,
                    currency=validate_currency(currency),
                    max_payments=max_payments,
                    success_message=success_message[:200],
                )
        except IntegrityError:
            continue
    raise BilyonError("Could not create link; try again", code="LINK_SLUG_EXHAUSTED", status_code=503)


def link_out(link: PaymentLink) -> dict[str, Any]:
    return {
        "id": str(link.id),
        "livemode": link.livemode,
        "slug": link.slug,
        "title": link.title,
        "description": link.description,
        "amount": link.amount,
        "min_amount": link.min_amount,
        "currency": link.currency,
        "active": link.active,
        "max_payments": link.max_payments,
        "payments_count": link.payments_count,
        "total_collected": link.total_collected,
        "success_message": link.success_message,
        "url": f"{_base()}/l/{link.slug}",
        "deep_link": f"bilyon://link/{link.slug}",
        "merchant": merchants.merchant_public(link.merchant),
        "created_at": link.created_at.isoformat(),
    }


def get_link(slug: str) -> PaymentLink:
    link = PaymentLink.objects.select_related("merchant").filter(slug=slug).first()
    if link is None:
        raise NotFound("This payment link doesn't exist", code="LINK_NOT_FOUND")
    return link


def checkout_for_link(link: PaymentLink, amount: int | None = None) -> Payment:
    """A fresh 30-minute checkout for one payer of this link."""
    if not link.active:
        raise LinkGone("This payment link is no longer active")
    if link.max_payments is not None and link.payments_count >= link.max_payments:
        raise LinkGone("This payment link has reached its limit")
    amt = link.amount if link.amount is not None else amount
    if not amt or amt <= 0:
        raise BilyonError("Enter an amount", code="AMOUNT_REQUIRED")
    if link.min_amount and amt < link.min_amount:
        raise BilyonError(
            "Amount is below this link's minimum", code="AMOUNT_TOO_LOW", detail={"min_amount": link.min_amount}
        )
    return merchants.initialize(
        link.merchant,
        amount=amt,
        currency=link.currency,
        title=link.title,
        description=link.description,
        channel=Payment.Channel.LINK,
        ttl_seconds=1800,
        metadata={"link_id": str(link.id), "link_slug": link.slug},
        livemode=link.livemode,
    )


class LinkGone(BilyonError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="LINK_INACTIVE", status_code=410)


# --- invoices -----------------------------------------------------------------------------------------------------
def _clean_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not items:
        raise BilyonError("Add at least one line item", code="INVOICE_EMPTY")
    out = []
    for it in items[:50]:
        desc = str(it.get("description", "")).strip()[:120]
        qty = int(it.get("quantity", 1))
        unit = int(it.get("unit_amount", 0))
        if not desc or qty <= 0 or unit <= 0:
            raise BilyonError(
                "Each line needs a description, a quantity and a positive price", code="INVALID_LINE_ITEM"
            )
        out.append({"description": desc, "quantity": qty, "unit_amount": unit, "amount": qty * unit})
    return out


def _next_number(m: Merchant, livemode: bool, attempt: int = 0) -> str:
    """Sequential per business and mode (INV-0001, TEST-0001). The unique constraint + retry covers races."""
    count = Invoice.objects.filter(merchant=m, livemode=livemode).count()
    return f"{'INV' if livemode else 'TEST'}-{count + 1 + attempt:04d}"


def create_invoice(
    m: Merchant,
    *,
    customer_name: str,
    currency: str,
    items: list[dict[str, Any]],
    due_date: date,
    customer_phone: str = "",
    customer_email: str = "",
    memo: str = "",
    tax_bps: int = 0,
    livemode: bool = True,
    send: bool = False,
) -> Invoice:
    from apps.accounts.phone import normalize_phone

    if not customer_name.strip():
        raise BilyonError("Customer name is required", code="CUSTOMER_REQUIRED")
    if due_date < timezone.localdate():
        raise BilyonError("Due date can't be in the past", code="INVALID_DUE_DATE")
    if not 0 <= tax_bps <= 5000:
        raise BilyonError("Tax must be between 0% and 50%", code="INVALID_TAX")
    lines = _clean_items(items)
    subtotal = sum(i["amount"] for i in lines)
    tax = (subtotal * tax_bps + 5000) // 10000
    phone = normalize_phone(customer_phone) if customer_phone else ""
    for attempt in range(5):
        try:
            with transaction.atomic():
                inv = Invoice.objects.create(
                    merchant=m,
                    livemode=livemode,
                    number=_next_number(m, livemode, attempt),
                    customer_name=customer_name[:120],
                    customer_phone=phone,
                    customer_email=customer_email[:120],
                    currency=validate_currency(currency),
                    items=lines,
                    subtotal=subtotal,
                    tax_bps=tax_bps,
                    tax=tax,
                    total=subtotal + tax,
                    memo=memo[:500],
                    due_date=due_date,
                    customer=User.objects.filter(phone=phone, is_active=True).first() if phone else None,
                )
                break
        except IntegrityError:
            continue
    else:
        raise BilyonError("Could not number the invoice; try again", code="INVOICE_NUMBER", status_code=503)
    if send:
        send_invoice(inv)
    return inv


def send_invoice(inv: Invoice) -> Invoice:
    from apps.accounts import phone as phone_svc

    with transaction.atomic():
        inv = Invoice.objects.select_for_update(of=("self",)).select_related("merchant").get(id=inv.id)
        if inv.status not in (Invoice.Status.DRAFT, Invoice.Status.OPEN):
            raise Conflict(f"This invoice is {inv.status.lower()}", code="INVOICE_NOT_OPEN")
        inv.status, inv.sent_at = Invoice.Status.OPEN, timezone.now()
        inv.save(update_fields=["status", "sent_at"])
        webhooks.emit(inv.merchant, "invoice.sent", invoice_out(inv), livemode=inv.livemode)
        if inv.customer_id and inv.livemode:
            publish(
                inv.customer_id,
                "invoice.received",
                {
                    "invoice_id": str(inv.id),
                    "number": inv.number,
                    "merchant": inv.merchant.name,
                    "amount": inv.total,
                    "currency": inv.currency,
                },
            )
    if inv.customer_phone and inv.livemode:
        transaction.on_commit(
            lambda: phone_svc.send_sms(
                inv.customer_phone,
                f"{inv.merchant.name} sent you invoice {inv.number} for "
                f"{_fmt(inv.total, inv.currency)}, due {inv.due_date:%d %b}. Pay: {_base()}/i/{inv.id}",
            )
        )
    return inv


def _fmt(amount: int, currency: str) -> str:
    from apps.core.currency import MINOR_UNITS

    exp = MINOR_UNITS.get(currency, 2)
    return f"{amount / 10**exp:,.{exp}f} {currency}"


def void_invoice(inv: Invoice, uncollectible: bool = False) -> Invoice:
    with transaction.atomic():
        inv = Invoice.objects.select_for_update(of=("self",)).select_related("merchant").get(id=inv.id)
        if inv.status in (Invoice.Status.PAID, Invoice.Status.VOID):
            raise Conflict(f"This invoice is {inv.status.lower()}", code="INVOICE_NOT_OPEN")
        inv.status = Invoice.Status.UNCOLLECTIBLE if uncollectible else Invoice.Status.VOID
        inv.voided_at = timezone.now()
        inv.save(update_fields=["status", "voided_at"])
        if inv.payment_id:
            Payment.objects.filter(id=inv.payment_id, status=Payment.Status.PENDING).update(
                status=Payment.Status.CANCELLED
            )
        webhooks.emit(inv.merchant, "invoice.voided", invoice_out(inv), livemode=inv.livemode)
    return inv


def checkout_for_invoice(inv: Invoice) -> Payment:
    """Reuse the invoice's pending checkout, or open a new one."""
    with transaction.atomic():
        inv = Invoice.objects.select_for_update(of=("self",)).select_related("merchant").get(id=inv.id)
        if inv.status != Invoice.Status.OPEN:
            raise Conflict(
                f"This invoice is {inv.status.lower()}", code="INVOICE_NOT_OPEN", detail={"status": inv.status.lower()}
            )
        if inv.payment_id:
            p = Payment.objects.filter(id=inv.payment_id).first()
            if p and p.status == Payment.Status.PENDING and p.expires_at > timezone.now() + timedelta(minutes=2):
                return p
        p = merchants.initialize(
            inv.merchant,
            amount=inv.total,
            currency=inv.currency,
            tx_ref=f"{inv.number}-{uuid.uuid4().hex[:6]}",
            title=f"Invoice {inv.number}",
            description=inv.memo[:240],
            channel=Payment.Channel.INVOICE,
            ttl_seconds=1800,
            metadata={"invoice_id": str(inv.id), "invoice_number": inv.number},
            customer_phone=inv.customer_phone,
            customer_name=inv.customer_name,
            livemode=inv.livemode,
        )
        inv.payment = p
        inv.save(update_fields=["payment"])
    return p


def invoice_out(inv: Invoice) -> dict[str, Any]:
    overdue = inv.status == Invoice.Status.OPEN and inv.due_date < timezone.localdate()
    return {
        "id": str(inv.id),
        "livemode": inv.livemode,
        "number": inv.number,
        "status": inv.status.lower(),
        "overdue": overdue,
        "customer_name": inv.customer_name,
        "customer_phone": inv.customer_phone or None,
        "customer_email": inv.customer_email or None,
        "currency": inv.currency,
        "items": inv.items,
        "subtotal": inv.subtotal,
        "tax_bps": inv.tax_bps,
        "tax": inv.tax,
        "total": inv.total,
        "memo": inv.memo,
        "due_date": inv.due_date.isoformat(),
        "url": f"{_base()}/i/{inv.id}",
        "deep_link": f"bilyon://invoice/{inv.id}",
        "merchant": merchants.merchant_public(inv.merchant),
        "sent_at": inv.sent_at.isoformat() if inv.sent_at else None,
        "paid_at": inv.paid_at.isoformat() if inv.paid_at else None,
        "created_at": inv.created_at.isoformat(),
    }


def remind_overdue(now: datetime | None = None) -> int:
    """One SMS reminder per overdue invoice (live, with a phone), the day after the due date."""
    from apps.accounts import phone as phone_svc

    today = timezone.localtime(now or timezone.now()).date()
    n = 0
    for inv in Invoice.objects.select_related("merchant").filter(
        status=Invoice.Status.OPEN, livemode=True, due_date__lt=today, reminder_sent_at__isnull=True
    )[:200]:
        Invoice.objects.filter(id=inv.id).update(reminder_sent_at=timezone.now())
        if inv.customer_phone:
            phone_svc.send_sms(
                inv.customer_phone,
                f"Reminder: invoice {inv.number} from {inv.merchant.name} "  # noqa: SLF001
                f"({_fmt(inv.total, inv.currency)}) is overdue. Pay: {_base()}/i/{inv.id}",
            )
        n += 1
    return n


# --- subscriptions ------------------------------------------------------------------------------------------------
def _add_interval(start: datetime, interval: str, count: int) -> datetime:
    if interval == Plan.Interval.DAY:
        return start + timedelta(days=count)
    if interval == Plan.Interval.WEEK:
        return start + timedelta(weeks=count)
    months = count * (12 if interval == Plan.Interval.YEAR else 1)
    y, mo = divmod(start.month - 1 + months, 12)
    year, month = start.year + y, mo + 1
    import calendar

    day = min(start.day, calendar.monthrange(year, month)[1])  # Jan 31 + 1 month -> Feb 28/29
    return start.replace(year=year, month=month, day=day)


def create_plan(
    m: Merchant,
    *,
    name: str,
    amount: int,
    currency: str,
    interval: str = "month",
    interval_count: int = 1,
    trial_days: int = 0,
    description: str = "",
    livemode: bool = True,
) -> Plan:
    if not name.strip() or amount <= 0:
        raise BilyonError("A plan needs a name and a positive price", code="INVALID_PLAN")
    if interval not in Plan.Interval.values or not 1 <= interval_count <= 12 or not 0 <= trial_days <= 90:
        raise BilyonError("Invalid billing interval or trial", code="INVALID_PLAN")
    return Plan.objects.create(
        merchant=m,
        livemode=livemode,
        name=name.strip()[:80],
        amount=amount,
        currency=validate_currency(currency),
        interval=interval,
        interval_count=interval_count,
        trial_days=trial_days,
        description=description[:240],
    )


def plan_out(p: Plan) -> dict[str, Any]:
    every = p.interval if p.interval_count == 1 else f"{p.interval_count} {p.interval}s"
    return {
        "id": str(p.id),
        "livemode": p.livemode,
        "name": p.name,
        "description": p.description,
        "amount": p.amount,
        "currency": p.currency,
        "interval": p.interval,
        "interval_count": p.interval_count,
        "every": every,
        "trial_days": p.trial_days,
        "active": p.active,
        "subscribers": p.subscriptions.exclude(status=Subscription.Status.CANCELED).count(),
        "deep_link": f"bilyon://subscribe/{p.id}",
        "url": f"{_base()}/s/{p.id}",
        "merchant": merchants.merchant_public(p.merchant),
        "created_at": p.created_at.isoformat(),
    }


def sub_out(s: Subscription) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "status": s.status.lower(),
        "plan": plan_out(s.plan),
        "customer": {"handle": s.customer.handle, "name": s.customer.display_name, "phone": s.customer.phone},
        "current_period_start": s.current_period_start.isoformat(),
        "current_period_end": s.current_period_end.isoformat(),
        "cancel_at_period_end": s.cancel_at_period_end,
        "failed_attempts": s.failed_attempts,
        "next_retry_at": s.next_retry_at.isoformat() if s.next_retry_at else None,
        "canceled_at": s.canceled_at.isoformat() if s.canceled_at else None,
        "cancel_reason": s.cancel_reason or None,
        "mandate_approved_at": s.mandate_approved_at.isoformat(),
        "created_at": s.created_at.isoformat(),
    }


def _charge(sub: Subscription, attempt_key: str) -> Payment:
    """One renewal under the mandate (no PIN prompt: the customer approved recurring charges)."""
    plan = sub.plan
    p = merchants.initialize(
        plan.merchant,
        amount=plan.amount,
        currency=plan.currency,
        tx_ref=f"sub-{str(sub.id)[:8]}-{attempt_key}"[:64],
        title=plan.name,
        channel=Payment.Channel.SUBSCRIPTION,
        ttl_seconds=600,
        metadata={"subscription_id": str(sub.id), "plan_id": str(plan.id)},
    )
    return merchants.confirm(sub.customer, p.id, f"sub:{sub.id}:{attempt_key}")


def subscribe(customer: User, plan_id: uuid.UUID) -> Subscription:
    """Called after the customer confirmed the mandate with their PIN (step-up checked by the view)."""
    plan = Plan.objects.select_related("merchant").filter(id=plan_id).first()
    if plan is None or not plan.active:
        raise NotFound("This plan isn't available", code="PLAN_NOT_FOUND")
    if not plan.livemode:
        raise BilyonError("Test plans can't be subscribed to with a real wallet", code="TEST_MODE_PAYMENT")
    if plan.merchant.owner_id == customer.id:
        raise BilyonError("You can't subscribe to your own plan", code="PAY_SELF")
    now = timezone.now()
    with transaction.atomic():
        if (
            Subscription.objects.filter(plan=plan, customer=customer)
            .exclude(status=Subscription.Status.CANCELED)
            .exists()
        ):
            raise Conflict("You're already subscribed to this plan", code="ALREADY_SUBSCRIBED")
        trial = plan.trial_days > 0
        end = now + timedelta(days=plan.trial_days) if trial else _add_interval(now, plan.interval, plan.interval_count)
        sub = Subscription.objects.create(
            plan=plan,
            customer=customer,
            status=Subscription.Status.TRIALING if trial else Subscription.Status.ACTIVE,
            current_period_start=now,
            current_period_end=end,
            mandate_approved_at=now,
        )
        if not trial:
            sub.last_payment = _charge(sub, "p1")  # raises (and rolls back the subscription) if the charge fails
            sub.save(update_fields=["last_payment"])
        webhooks.emit(plan.merchant, "subscription.created", sub_out(sub))
    return sub


def cancel(sub: Subscription, *, immediately: bool, reason: str) -> Subscription:
    with transaction.atomic():
        sub = (
            Subscription.objects.select_for_update(of=("self",))
            .select_related("plan__merchant", "customer")
            .get(id=sub.id)
        )
        if sub.status == Subscription.Status.CANCELED:
            return sub
        if immediately or sub.status == Subscription.Status.PAST_DUE:
            sub.status, sub.canceled_at, sub.cancel_reason = Subscription.Status.CANCELED, timezone.now(), reason
            sub.cancel_at_period_end = False
            webhooks.emit(sub.plan.merchant, "subscription.canceled", sub_out(sub))
        else:
            sub.cancel_at_period_end, sub.cancel_reason = True, reason
        sub.save()
    return sub


def renew_due(now: datetime | None = None, limit: int = 200) -> dict[str, int]:
    """Bill every subscription whose period ended (and retry past-due ones). Safe to run from several workers:
    each subscription is row-locked and the charge's idempotency key is derived from the period."""
    now = now or timezone.now()
    stats = {"renewed": 0, "failed": 0, "canceled": 0}
    due = Subscription.objects.filter(
        status__in=[Subscription.Status.ACTIVE, Subscription.Status.TRIALING, Subscription.Status.PAST_DUE],
        current_period_end__lte=now,
    ).values_list("id", flat=True)[:limit]
    for sid in list(due):
        with transaction.atomic():
            sub = (
                Subscription.objects.select_for_update(of=("self",), skip_locked=True)
                .select_related("plan__merchant", "customer")
                .filter(id=sid)
                .first()
            )
            if sub is None or sub.current_period_end > now:
                continue
            if sub.status == Subscription.Status.PAST_DUE and sub.next_retry_at and sub.next_retry_at > now:
                continue
            m = sub.plan.merchant
            if sub.cancel_at_period_end:
                sub.status, sub.canceled_at = Subscription.Status.CANCELED, now
                sub.save(update_fields=["status", "canceled_at"])
                webhooks.emit(m, "subscription.canceled", sub_out(sub))
                stats["canceled"] += 1
                continue
            key = f"{sub.current_period_end:%Y%m%d%H%M}-a{sub.failed_attempts}"
            try:
                with transaction.atomic():
                    pay = _charge(sub, key)
            except BilyonError as exc:
                sub.failed_attempts += 1
                if sub.failed_attempts > len(DUNNING_DAYS):
                    sub.status, sub.canceled_at, sub.cancel_reason = Subscription.Status.CANCELED, now, "payment_failed"
                    sub.next_retry_at = None
                    webhooks.emit(m, "subscription.canceled", sub_out(sub))
                    stats["canceled"] += 1
                else:
                    sub.status = Subscription.Status.PAST_DUE
                    sub.next_retry_at = now + timedelta(days=DUNNING_DAYS[sub.failed_attempts - 1])
                    webhooks.emit(m, "subscription.past_due", {**sub_out(sub), "error": exc.code})
                    stats["failed"] += 1
                sub.save()
                publish(
                    sub.customer_id,
                    "subscription.payment_failed",
                    {
                        "subscription_id": str(sub.id),
                        "merchant": m.name,
                        "amount": sub.plan.amount,
                        "currency": sub.plan.currency,
                        "reason": exc.message,
                    },
                )
                continue
            start = sub.current_period_end if sub.status != Subscription.Status.PAST_DUE else now
            sub.current_period_start = start
            sub.current_period_end = _add_interval(start, sub.plan.interval, sub.plan.interval_count)
            sub.status, sub.failed_attempts, sub.next_retry_at, sub.last_payment = (
                Subscription.Status.ACTIVE,
                0,
                None,
                pay,
            )
            sub.save()
            webhooks.emit(m, "subscription.renewed", sub_out(sub))
            stats["renewed"] += 1
    return stats


def get_sub_for_merchant(m: Merchant, sub_id: uuid.UUID) -> Subscription:
    s = Subscription.objects.select_related("plan__merchant", "customer").filter(id=sub_id, plan__merchant=m).first()
    if s is None:
        raise NotFound("Subscription not found", code="SUBSCRIPTION_NOT_FOUND")
    return s


def get_sub_for_customer(customer: User, sub_id: uuid.UUID) -> Subscription:
    s = Subscription.objects.select_related("plan__merchant", "customer").filter(id=sub_id, customer=customer).first()
    if s is None:
        raise Forbidden("Subscription not found", code="SUBSCRIPTION_NOT_FOUND")
    return s
