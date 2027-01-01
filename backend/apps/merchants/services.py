"""Merchant payments.

Flows (all settle through the double-entry ledger in one transaction):
* **Checkout** (Chapa / Stripe style): the merchant's server calls `initialize` with its own `tx_ref`, sends
  the customer to the hosted page (QR code + "pay with phone number"), or opens the `bilyon://checkout/<id>`
  deep link. Its server then calls `verify` (or trusts a signed webhook) before delivering goods.
* **Push-to-pay** (direct charge): the merchant pushes the payment to a customer's phone number; the
  customer's app shows a prompt and they approve it with their PIN.
* **Buy goods** (telebirr style): the customer enters the merchant's 6-digit short code and an amount in the app.
* **Charge later** (`capture: "manual"`, like a hotel deposit): the customer's money is set aside (AUTH_HOLD) and the
  business charges all or part of it within a week with `capture`. Whatever it doesn't charge goes back by itself.
* **telebirr, M-PESA, cards** (apps/methods): the money arrives from outside (FUNDING) instead of a wallet.

Test mode (Stripe-style): payments created with a `bsk_test_` key (or in the dashboard's test mode) never touch
the ledger. They are completed with the simulator on the checkout page, or by pushing to a magic test phone number
(`TEST_PHONE_SUCCEEDS` approves, `TEST_PHONE_DECLINES` declines). Webhooks fire with `livemode: false`, and only to
test-mode endpoints.

Settlement entry: customer wallet -amount, merchant balance +(amount - fee - shares), each partner's business balance
+share (partners.py), platform fee revenue +fee. Customer spending limits apply. Refunds (full or partial, never more
than was paid) go back the way they came; the processing fee is not returned (as with Stripe). Payouts move the
merchant balance into the owner's personal wallet.
"""
from __future__ import annotations

import re
import secrets
import string
import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, models, transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services import check_public_name
from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, Conflict, Forbidden, Gone, NotFound
from apps.events.publisher import publish
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountKind
from apps.ledger.services import Leg
from apps.merchants import partners, webhooks
from apps.merchants.models import ApiKey, Merchant, Payment, PaymentShare, Refund
from apps.merchants.signals import payment_failed, payment_succeeded
from apps.merchants.team import PERMISSIONS

Status = Payment.Status
TEST_PHONE_SUCCEEDS = "+251900000001"
TEST_PHONE_DECLINES = "+251900000002"
_REF_ALPHABET = string.ascii_uppercase + string.digits


def _new_ref_id() -> str:
    return "BL" + "".join(secrets.choice(_REF_ALPHABET) for _ in range(10))


def fee_for(amount: int, bps: int) -> int:
    """Round half up to the minor unit; never more than the amount."""
    return min(amount, (amount * bps + 5000) // 10000)


# --- merchants --------------------------------------------------------------------------------------------------
def create_merchant(owner: User, name: str, category: str) -> Merchant:
    if Merchant.objects.filter(owner=owner).exists():
        raise Conflict("You already have a business account", code="MERCHANT_EXISTS")
    name = check_public_name(name)
    if not 2 <= len(name) <= 80:
        raise BilyonError("Business name must be 2-80 characters", code="INVALID_NAME")
    for _ in range(20):
        code = f"{secrets.randbelow(900000) + 100000}"
        try:
            with transaction.atomic():
                return Merchant.objects.create(owner=owner, name=name, short_code=code, category=category,
                                               fee_bps=settings.BILYON["MERCHANT_FEE_BPS"])
        except IntegrityError:
            if Merchant.objects.filter(owner=owner).exists():
                raise Conflict("You already have a business account", code="MERCHANT_EXISTS") from None
    raise BilyonError("Could not allocate a short code; try again", code="SHORT_CODE_EXHAUSTED", status_code=503)


def update_profile(m: Merchant, d: dict[str, Any]) -> Merchant:
    """Everything here is shown to strangers on payment pages, so each field is checked, not just stored."""
    name = check_public_name(d["name"]) if "name" in d else m.name
    if name != m.name and m.verified_at is not None:
        raise BilyonError("Your business name was checked against your licence. Contact support to change it.",
                          code="NAME_VERIFIED")
    if not 2 <= len(name) <= 80:
        raise BilyonError("Business name must be 2-80 characters", code="INVALID_NAME")
    m.name = name
    if "category" in d:
        if d["category"] not in Merchant.Category.values:
            raise BilyonError("Choose a category from the list", code="INVALID_CATEGORY")
        m.category = d["category"]
    if "brand_color" in d:
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", d["brand_color"].strip()):
            raise BilyonError("Brand colour must look like #0C3A2B", code="INVALID_COLOR")
        m.brand_color = d["brand_color"].strip()
    if "website" in d:
        site = d["website"].strip()[:200]
        if site and not re.match(r"https?://[^\s\"'<>]+$", site):
            raise BilyonError("Website must start with https://", code="INVALID_URL")
        m.website = site
    if "support_phone" in d:
        phone = re.sub(r"[\s().-]", "", d["support_phone"])  # may be a landline or a short number
        if phone and not re.fullmatch(r"\+?\d{3,15}", phone):
            raise BilyonError("Check the support phone number", code="INVALID_PHONE")
        m.support_phone = phone
    if "support_email" in d:
        mail = d["support_email"].strip()[:120]
        if mail and not re.fullmatch(r"[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+", mail):
            raise BilyonError("Check the support email", code="INVALID_EMAIL")
        m.support_email = mail
    if "statement_descriptor" in d:
        m.statement_descriptor = re.sub(r"[^\w .&-]", "", d["statement_descriptor"]).strip()[:22]
    m.save()
    return m


def set_origin(m: Merchant, raw: str, add: bool) -> None:
    """A website that may show our checkout inside its own page: scheme and host only, https outside development."""
    from urllib.parse import urlsplit

    u = urlsplit((raw or "").strip())
    local = settings.BILYON["WEBHOOK_ALLOW_PRIVATE"] and u.hostname in ("localhost", "127.0.0.1")
    if (u.scheme != "https" and not (local and u.scheme == "http")) or not u.hostname or u.username or \
            not re.fullmatch(r"[A-Za-z0-9.-]+(:\d{1,5})?", u.netloc):
        raise BilyonError("Give the website's address, like https://shop.example", code="INVALID_ORIGIN")
    origin = f"{u.scheme}://{u.netloc.lower()}"
    have = [o for o in m.allowed_origins if o != origin]
    if add and len(have) >= 10:
        raise BilyonError("At most 10 websites", code="ORIGIN_LIMIT")
    m.allowed_origins = [*have, origin] if add else have
    m.save(update_fields=["allowed_origins"])


def merchant_of(user: User) -> Merchant:
    m = Merchant.objects.filter(owner=user).first()
    if m is None:
        raise NotFound("Create a business account first", code="NOT_A_MERCHANT")
    return m


def lookup(short_code: str) -> Merchant:
    m = Merchant.objects.filter(short_code=(short_code or "").strip(), status=Merchant.Status.ACTIVE).first()
    if m is None:
        raise NotFound("No merchant with this short code", code="MERCHANT_NOT_FOUND")
    return m


def merchant_public(m: Merchant) -> dict[str, Any]:
    return {"id": str(m.id), "name": m.name, "short_code": m.short_code, "category": m.category,
            "verified": m.verified_at is not None and m.status == Merchant.Status.ACTIVE}


# --- API keys ---------------------------------------------------------------------------------------------------
def _key_hash(raw: str) -> str:
    import hashlib

    return hashlib.sha256(raw.encode()).hexdigest()


def create_keys(m: Merchant, revoke_existing: bool = False, livemode: bool = True) -> dict[str, Any]:
    """A new secret key for one mode, shown once. Pages and apps never need a key: they only get a checkout address."""
    mode = "live" if livemode else "test"
    with transaction.atomic():
        if revoke_existing:
            ApiKey.objects.filter(merchant=m, livemode=livemode, revoked_at__isnull=True
                                  ).update(revoked_at=timezone.now())
        raw = f"bsk_{mode}_" + secrets.token_urlsafe(32)
        k = ApiKey.objects.create(merchant=m, kind=ApiKey.Kind.SECRET, livemode=livemode, prefix=raw[:13],
                                  key_hash=_key_hash(raw), last4=raw[-4:])
    return {"secret": {**key_out(k), "key": raw}}


def authenticate_key(raw: str) -> tuple[Merchant, ApiKey]:
    k = (ApiKey.objects.select_related("merchant", "merchant__owner")
         .filter(key_hash=_key_hash(raw), revoked_at__isnull=True).first())
    if k is None:
        raise Forbidden("Invalid API key", code="INVALID_API_KEY")
    if k.merchant.status != Merchant.Status.ACTIVE:
        raise Forbidden("Merchant account is suspended", code="MERCHANT_SUSPENDED")
    now = timezone.now()
    if k.last_used_at is None or now - k.last_used_at > timedelta(minutes=1):
        ApiKey.objects.filter(id=k.id).update(last_used_at=now)
    return k.merchant, k


def key_out(k: ApiKey) -> dict[str, Any]:
    return {"id": str(k.id), "kind": k.kind, "livemode": k.livemode, "prefix": k.prefix, "last4": k.last4,
            "created_at": k.created_at.isoformat(),
            "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
            "revoked": k.revoked_at is not None}


# --- payments ---------------------------------------------------------------------------------------------------
def out(p: Payment) -> dict[str, Any]:
    base = webhooks.payment_payload(p)
    base.update({"merchant": merchant_public(p.merchant), "refundable": p.amount - p.amount_refunded
                 if p.status == Status.SUCCEEDED else 0,
                 "expires_at": p.expires_at.isoformat(),
                 "checkout_url": f"{settings.BILYON['CHECKOUT_BASE_URL'].rstrip('/')}/{p.id}",
                 "deep_link": f"bilyon://checkout/{p.id}", "return_url": p.return_url or None,
                 "entry_id": str(p.entry_id) if p.entry_id else None})
    return base


def expire_due(now: Any = None) -> int:
    n, now = 0, now or timezone.now()
    # somebody is typing their PIN at telebirr right now: give them a few minutes
    paying = Payment.objects.filter(attempts__status="WAITING", attempts__created_at__gt=now - timedelta(minutes=10))
    for p in Payment.objects.filter(status=Status.PENDING, expires_at__lte=now).exclude(id__in=paying.values("id"))[:500]:
        with transaction.atomic():
            locked = Payment.objects.select_for_update(of=("self",)).select_related("merchant").get(id=p.id)
            if locked.status == Status.PENDING and locked.expires_at <= now:
                locked.status = Status.EXPIRED
                locked.save(update_fields=["status"])
                webhooks.emit_payment(locked, "payment.expired")
                n += 1
    return n


def initialize(m: Merchant, *, amount: int, currency: str, tx_ref: str | None = None, title: str = "",
               description: str = "", callback_url: str = "", return_url: str = "", customer_phone: str = "",
               customer_email: str = "", customer_name: str = "", metadata: dict[str, Any] | None = None,
               ttl_seconds: int | None = None, channel: str = Payment.Channel.CHECKOUT, livemode: bool = True,
               capture_method: str = Payment.Capture.AUTOMATIC, shares: list[dict[str, Any]] | None = None) -> Payment:
    if m.status != Merchant.Status.ACTIVE:
        raise Forbidden("Merchant account is suspended", code="MERCHANT_SUSPENDED")
    if amount <= 0:
        raise BilyonError("Amount must be positive", code="INVALID_AMOUNT")
    tx_ref = (tx_ref or f"tx-{uuid.uuid4().hex[:16]}").strip()
    if not 1 <= len(tx_ref) <= 64:
        raise BilyonError("tx_ref must be 1-64 characters", code="INVALID_TX_REF")
    if callback_url:
        webhooks.validate_url(callback_url)
    if return_url and not return_url.startswith(("https://", "http://")):
        raise BilyonError("return_url must be an http(s) URL", code="INVALID_RETURN_URL")
    ttl = ttl_seconds or settings.BILYON["CHECKOUT_TTL_SECONDS"]
    if not 60 <= ttl <= 7 * 24 * 3600:
        raise BilyonError("ttl_seconds must be between 60 seconds and 7 days", code="INVALID_TTL")
    if customer_phone:
        from apps.accounts.phone import normalize_phone

        customer_phone = normalize_phone(customer_phone)
    from apps.methods.catalog import highest_fee_bps

    most = amount - fee_for(amount, max(m.fee_bps, highest_fee_bps()))  # the customer may pay with a dearer method
    rules = partners.rules(m, amount, most, shares)
    try:
        with transaction.atomic():
            p = Payment.objects.create(
                merchant=m, livemode=livemode, tx_ref=tx_ref, ref_id=_new_ref_id(), amount=amount,
                capture=capture_method,
                currency=validate_currency(currency),
                title=title[:80], description=description[:240], callback_url=callback_url, return_url=return_url,
                customer_phone=customer_phone, customer_email=customer_email[:120], customer_name=customer_name[:120],
                metadata=metadata or {}, channel=channel, expires_at=timezone.now() + timedelta(seconds=ttl))
            PaymentShare.objects.bulk_create([PaymentShare(payment=p, partner=pt, percent_bps=bps, flat_amount=flat)
                                              for pt, bps, flat in rules])
            return p
    except IntegrityError as exc:
        raise Conflict("A payment with this tx_ref already exists", code="DUPLICATE_TX_REF",
                       detail={"tx_ref": tx_ref}) from exc


def get_for_merchant(m: Merchant, tx_ref: str, livemode: bool = True) -> Payment:
    p = Payment.objects.select_related("merchant", "customer").filter(merchant=m, livemode=livemode,
                                                                      tx_ref=tx_ref).first()
    if p is None:
        raise NotFound("No payment with this tx_ref", code="PAYMENT_NOT_FOUND")
    return p


def get_public(payment_id: uuid.UUID) -> Payment:
    p = Payment.objects.select_related("merchant", "customer").filter(id=payment_id).first()
    if p is None:
        raise NotFound("Payment not found", code="PAYMENT_NOT_FOUND")
    if p.status == Status.PENDING and p.expires_at <= timezone.now():
        expire_due()
        p.refresh_from_db()
    return p


def _meta(p: Payment, **extra: Any) -> dict[str, Any]:
    m = p.merchant
    return {"merchant": {"name": m.name, "short_code": m.short_code}, "ref_id": p.ref_id, "tx_ref": p.tx_ref,
            "payment_id": str(p.id), "title": p.title, **extra}


def _fee(p: Payment) -> int:
    from apps.methods.catalog import fee_bps

    return fee_for(p.amount, fee_bps(p.method, p.merchant))


def _book_sale(p: Payment, src: Account, *, kind: str, limit_payer: uuid.UUID | None, meta: dict[str, Any]) -> None:
    """The one entry every live sale ends in. `p` is row-locked by the caller and its amount is final."""
    m, fee = p.merchant, _fee(p)
    shares = partners.share_out(p, p.amount - fee)
    own = p.amount - fee - sum(leg.amount for leg in shares)
    legs = [Leg(src.id, -p.amount, p.currency), *shares]
    if own:
        legs.append(Leg(ledger.get_or_create_account(m.owner_id, AccountKind.MERCHANT_BALANCE, p.currency).id, own,
                        p.currency))
    if fee:
        legs.append(Leg(ledger.system(AccountKind.FEE_REVENUE, p.currency).id, fee, p.currency))
    p.entry, _ = ledger.post_entry(kind=kind, legs=legs, idempotency_key=f"mpay:{p.id}", limit_payer=limit_payer,
                                   description=f"{m.name} {p.ref_id}", metadata=_meta(p, fee=fee, **meta))
    p.status, p.fee, p.paid_at = Status.SUCCEEDED, fee, timezone.now()


def _announce(p: Payment, payer: str) -> None:
    """Tell everybody a sale went through: webhooks, invoices and links, the owner, and whoever is at a till."""
    m = p.merchant
    webhooks.emit_payment(p, "payment.succeeded")
    payment_succeeded.send(sender=Payment, payment=p)
    if not p.livemode:
        return
    shares = list(p.shares.filter(amount__gt=0).select_related("partner__business"))
    sale = {"payment_id": str(p.id), "ref_id": p.ref_id, "tx_ref": p.tx_ref, "amount": p.amount, "currency": p.currency,
            "net": p.amount - p.fee - sum(s.amount for s in shares), "customer": payer, "title": p.title,
            "merchant_id": str(m.id), "merchant": m.name, "channel": p.channel.lower(), "method": p.method}
    publish(m.owner_id, "merchant.payment_received", sale)
    for uid in m.members.filter(role__in=PERMISSIONS["accept"]).values_list("user_id", flat=True):
        publish(uid, "merchant.payment_received", sale, notify=False)  # tills show it; only the owner's inbox keeps it
    for s in shares:
        webhooks.emit(s.partner.business, "share.received", {"amount": s.amount, "currency": p.currency, "from": m.name,
                                                             "ref_id": p.ref_id})


def _settle(p: Payment, customer: User, idem: str, *, source: Account | None = None, kind: str = "MERCHANT_PAYMENT"
            ) -> None:
    """Move the money. `p` is row-locked by the caller and not yet paid. `source` is set when the money was already set
    aside (and counted against limits) earlier: offline money, or a payment that is charged later."""
    _book_sale(p, source or ledger.wallet(customer.id, p.currency), kind=kind,
               limit_payer=None if source else customer.id, meta={"customer": customer.handle, "request_key": idem})
    p.customer = customer
    if customer.phone and not p.customer_phone:
        p.customer_phone = customer.phone
    p.save(update_fields=["status", "amount", "fee", "entry", "customer", "paid_at", "customer_phone"])
    _announce(p, customer.display_name)
    publish(customer.id, "payment.updated", {"payment_id": str(p.id), "status": "succeeded"})


def settle_external(p: Payment, *, method: str, payer: str, reference: str) -> None:
    """telebirr, M-PESA or a card paid it: the money is in our account there. `p` is row-locked and not yet paid."""
    p.method, p.payer_label, p.failure_reason = method, payer[:60], ""
    if p.channel == Payment.Channel.PUSH:  # a request was waiting on somebody's phone: take it down again
        publish(p.customer_id, "payment.updated", {"payment_id": str(p.id), "status": "succeeded"})
        p.channel, p.customer, p.customer_phone = Payment.Channel.CHECKOUT, None, ""
    if p.livemode:
        _book_sale(p, ledger.system(AccountKind.FUNDING, p.currency), kind="EXTERNAL_PAYMENT", limit_payer=None,
                   meta={"method": method, "payer": payer, "reference": reference})
    else:
        p.status, p.fee, p.paid_at = Status.SUCCEEDED, _fee(p), timezone.now()
    p.save(update_fields=["status", "fee", "entry", "paid_at", "method", "payer_label", "failure_reason", "channel",
                          "customer", "customer_phone"])
    _announce(p, payer)


# --- charge later: set aside, charge, let go --------------------------------------------------------------------
def _mark_held(p: Payment) -> None:
    p.status, p.authorized_amount = Status.AUTHORIZED, p.amount
    p.capture_before = timezone.now() + timedelta(days=settings.BILYON["CAPTURE_DAYS"])
    p.save(update_fields=["status", "authorized_amount", "capture_before", "customer", "customer_phone"])
    webhooks.emit_payment(p, "payment.authorized")


def _hold(p: Payment, customer: User) -> None:
    ledger.transfer(source=ledger.wallet(customer.id, p.currency),
                    destination=ledger.system(AccountKind.AUTH_HOLD, p.currency), amount=p.amount, kind="PAYMENT_HOLD",
                    idempotency_key=f"mhold:{p.id}", limit_payer=customer.id, description=f"{p.merchant.name} {p.ref_id}",
                    metadata=_meta(p))
    p.customer = customer
    if customer.phone and not p.customer_phone:
        p.customer_phone = customer.phone
    _mark_held(p)
    publish(customer.id, "payment.updated", {"payment_id": str(p.id), "status": "authorized"})


def _give_back(p: Payment, amount: int, why: str) -> None:
    ledger.transfer(source=ledger.system(AccountKind.AUTH_HOLD, p.currency),
                    destination=ledger.wallet(p.customer_id, p.currency), amount=amount, kind="PAYMENT_HOLD_RELEASED",
                    idempotency_key=f"mrelease:{p.id}", description=f"{p.merchant.name} {p.ref_id}",
                    metadata=_meta(p, reason=why))


def _locked(m: Merchant, tx_ref: str, livemode: bool) -> Payment:
    p = Payment.objects.select_for_update(of=("self",)).select_related("merchant", "merchant__owner", "customer").filter(
        merchant=m, livemode=livemode, tx_ref=tx_ref).first()
    if p is None:
        raise NotFound("No payment with this tx_ref", code="PAYMENT_NOT_FOUND")
    return p


def capture(m: Merchant, tx_ref: str, amount: int | None = None, livemode: bool = True) -> Payment:
    """Charge a payment the customer already agreed to: all of it, or less. The rest goes back to them right away."""
    with transaction.atomic():
        p = _locked(m, tx_ref, livemode)
        held = p.authorized_amount or 0
        if p.status == Status.SUCCEEDED and held and (amount is None or amount == p.amount):
            return p  # the same charge again, after a dropped answer
        if p.status != Status.AUTHORIZED:
            raise Conflict(f"This payment is {p.status.lower()}, so there's nothing to charge", code="NOT_CAPTURABLE",
                           detail={"status": p.status.lower()})
        p.amount = held if amount is None else amount
        if not 0 < p.amount <= held:
            raise BilyonError("You can charge at most what the customer agreed to", code="INVALID_CAPTURE_AMOUNT",
                              detail={"most": held})
        if not p.livemode:
            p.status, p.fee, p.paid_at = Status.SUCCEEDED, _fee(p), timezone.now()
            p.save(update_fields=["status", "amount", "fee", "paid_at"])
            _announce(p, p.customer_name)
            return p
        if held > p.amount:
            _give_back(p, held - p.amount, "not_charged")
        _settle(p, p.customer, f"capture:{p.id}", source=ledger.system(AccountKind.AUTH_HOLD, p.currency))
        publish(p.customer_id, "payment.charged", {
            "payment_id": str(p.id), "merchant": m.name, "amount": p.amount, "returned": held - p.amount,
            "currency": p.currency, "ref_id": p.ref_id})
    return p


def _let_go(p: Payment, why: str) -> None:
    """`p` is row-locked and AUTHORIZED."""
    if p.livemode:
        _give_back(p, p.authorized_amount or p.amount, why)
    p.status, p.failure_reason = Status.CANCELLED, why
    p.save(update_fields=["status", "failure_reason"])
    webhooks.emit_payment(p, "payment.cancelled")
    if p.customer_id:
        publish(p.customer_id, "payment.released", {
            "payment_id": str(p.id), "merchant": p.merchant.name, "amount": p.authorized_amount, "currency": p.currency,
            "ref_id": p.ref_id})


def release_uncaptured(now: Any = None) -> int:
    """Nobody's money stays set aside because a shop forgot about it."""
    n, now = 0, now or timezone.now()
    for pid in Payment.objects.filter(status=Status.AUTHORIZED, capture_before__lte=now).values_list("id", flat=True)[:200]:
        with transaction.atomic():
            p = (Payment.objects.select_for_update(of=("self",), skip_locked=True).select_related("merchant", "customer")
                 .filter(id=pid, status=Status.AUTHORIZED).first())
            if p is not None:
                _let_go(p, "not_charged_in_time")
                n += 1
    return n


def confirm(customer: User, payment_id: uuid.UUID, idem: str) -> Payment:
    with transaction.atomic():
        p = Payment.objects.select_for_update(of=("self",)).select_related("merchant", "merchant__owner").filter(
            id=payment_id).first()
        if p is None:
            raise NotFound("Payment not found", code="PAYMENT_NOT_FOUND")
        if p.status in (Status.SUCCEEDED, Status.AUTHORIZED) and p.customer_id == customer.id:
            return p  # already paid by this customer (retry after a dropped response)
        if not p.livemode:
            raise BilyonError("This is a test payment. Complete it with the test simulator, not a real wallet.",
                              code="TEST_MODE_PAYMENT")
        if p.status != Status.PENDING:
            raise Conflict(f"This payment is {p.status.lower()}", code="PAYMENT_NOT_PENDING",
                           detail={"status": p.status.lower()})
        if p.expires_at <= timezone.now():
            raise Gone("This payment request has expired", code="PAYMENT_EXPIRED")
        if p.merchant.owner_id == customer.id:
            raise BilyonError("You cannot pay your own business", code="PAY_SELF")
        if p.channel == Payment.Channel.PUSH and p.customer_id and p.customer_id != customer.id:
            raise Forbidden("This payment was sent to another customer", code="PAYMENT_FORBIDDEN")
        if p.capture == Payment.Capture.MANUAL:
            _hold(p, customer)
        else:
            _settle(p, customer, idem)
    return p


def settle_touch(m: Merchant, customer: User, *, source: Account, amount: int, currency: str, token_hash: str,
                 order_id: uuid.UUID | None) -> Payment:
    """An offline touch payment reached us: record the sale and settle it from the payer's reserve. If the till was
    showing an open payment (same amount), that one is marked paid; otherwise the sale gets its own record. Runs
    inside the sync transaction."""
    p = None
    if order_id is not None:
        p = Payment.objects.select_for_update(of=("self",)).select_related("merchant", "merchant__owner").filter(
            id=order_id, merchant=m, livemode=True, amount=amount, currency=currency,
            status__in=[Status.PENDING, Status.EXPIRED]).first()
    if p is None:
        p = initialize(m, amount=amount, currency=currency, tx_ref=f"touch-{token_hash[:32]}", title="Touch payment",
                       channel=Payment.Channel.TOUCH, customer_name=customer.display_name)
    _settle(p, customer, token_hash[:64], source=source)
    return p


def settle_guest(p: Payment, customer: User, idem: str) -> None:
    """The customer proved who they are on the till's phone (apps/guestpay). Runs inside the caller's transaction."""
    if p.merchant.owner_id == customer.id:
        raise BilyonError("You cannot pay your own business", code="PAY_SELF")
    _settle(p, customer, idem, kind="GUEST_PAYMENT")


def decline(customer: User, payment_id: uuid.UUID) -> Payment:
    with transaction.atomic():
        p = Payment.objects.select_for_update(of=("self",)).select_related("merchant").filter(
            id=payment_id, customer=customer, channel=Payment.Channel.PUSH).first()
        if p is None:
            raise NotFound("Payment not found", code="PAYMENT_NOT_FOUND")
        if p.status != Status.PENDING:
            raise Conflict(f"This payment is {p.status.lower()}", code="PAYMENT_NOT_PENDING")
        p.status, p.failure_reason = Status.FAILED, "customer_declined"
        p.save(update_fields=["status", "failure_reason"])
        webhooks.emit_payment(p, "payment.failed")
        payment_failed.send(sender=Payment, payment=p)
    return p


def cancel(m: Merchant, tx_ref: str, livemode: bool = True) -> Payment:
    """Call off a payment nobody paid yet, or let go of one that was set aside but not charged."""
    with transaction.atomic():
        p = _locked(m, tx_ref, livemode)
        if p.status == Status.AUTHORIZED:
            _let_go(p, "released_by_business")
            return p
        if p.status != Status.PENDING:
            raise Conflict(f"This payment is {p.status.lower()}", code="PAYMENT_NOT_PENDING")
        p.status = Status.CANCELLED
        p.save(update_fields=["status"])
        webhooks.emit_payment(p, "payment.cancelled")
        if p.customer_id:
            publish(p.customer_id, "payment.updated", {"payment_id": str(p.id), "status": "cancelled"})
    return p


def push(m: Merchant, tx_ref: str, raw_phone: str, livemode: bool = True) -> Payment:
    """Direct charge: show a payment prompt on the customer's phone. At most 3 pushes per payment."""
    from apps.accounts.phone import normalize_phone

    phone = normalize_phone(raw_phone)
    if not livemode:
        if phone not in (TEST_PHONE_SUCCEEDS, TEST_PHONE_DECLINES):
            raise BilyonError("In test mode, push to 0900000001 (approves) or 0900000002 (declines)",
                              code="TEST_PHONE_REQUIRED")
        p = get_for_merchant(m, tx_ref, livemode=False)
        Payment.objects.filter(id=p.id).update(customer_phone=phone, channel=Payment.Channel.PUSH)
        return simulate(p.id, "success" if phone == TEST_PHONE_SUCCEEDS else "decline")
    customer = User.objects.filter(phone=phone, is_active=True).first()
    if customer is None:
        raise NotFound("No Bilyon wallet uses this phone number", code="CUSTOMER_NOT_FOUND")
    if customer.id == m.owner_id:
        raise BilyonError("You cannot push a payment to yourself", code="PAY_SELF")
    with transaction.atomic():
        p = (Payment.objects.select_for_update(of=("self",)).select_related("merchant")
             .filter(merchant=m, livemode=True, tx_ref=tx_ref).first())
        if p is None:
            raise NotFound("No payment with this tx_ref", code="PAYMENT_NOT_FOUND")
        if p.status != Status.PENDING or p.expires_at <= timezone.now():
            raise Conflict("Only pending payments can be pushed", code="PAYMENT_NOT_PENDING")
        if p.customer_id and p.customer_id != customer.id:
            raise Conflict("This payment was already sent to another customer", code="PAYMENT_ASSIGNED")
        if p.push_count >= 3:
            raise BilyonError("This payment was pushed too many times", code="PUSH_LIMIT", status_code=429)
        p.customer, p.customer_phone, p.channel = customer, phone, Payment.Channel.PUSH
        p.push_count += 1
        p.save(update_fields=["customer", "customer_phone", "channel", "push_count"])
        publish(customer.id, "payment.prompt", {
            "payment_id": str(p.id), "merchant": m.name, "short_code": m.short_code, "amount": p.amount,
            "currency": p.currency, "title": p.title, "ref_id": p.ref_id, "expires_at": p.expires_at.isoformat()})
    return p


def pending_prompts(customer: User) -> list[Payment]:
    return list(Payment.objects.select_related("merchant").filter(
        customer=customer, channel=Payment.Channel.PUSH, status=Status.PENDING, expires_at__gt=timezone.now())
        .order_by("-created_at")[:20])


def buy_goods(customer: User, short_code: str, amount: int, currency: str, reference: str, idem: str) -> Payment:
    m = lookup(short_code)
    if m.owner_id == customer.id:
        raise BilyonError("You cannot pay your own business", code="PAY_SELF")
    tx_ref = f"bg-{uuid.uuid5(uuid.NAMESPACE_URL, f'{customer.id}:{idem}').hex[:20]}"
    existing = Payment.objects.filter(merchant=m, tx_ref=tx_ref).first()
    if existing is not None:
        return confirm(customer, existing.id, idem)
    p = initialize(m, amount=amount, currency=currency, tx_ref=tx_ref, title=reference or "Purchase",
                   description=reference, channel=Payment.Channel.BUY_GOODS,
                   metadata={"reference": reference} if reference else {})
    return confirm(customer, p.id, idem)


def refund(m: Merchant, tx_ref: str, amount: int | None, reason: str, livemode: bool = True) -> Refund:
    """Back to wherever it came from: a Bilyon wallet at once; telebirr, M-PESA or a card when they confirm it."""
    with transaction.atomic():
        p = _locked(m, tx_ref, livemode)
        outside = p.method != "bilyon"
        if p.status != Status.SUCCEEDED or (p.livemode and p.customer_id is None and not outside):
            raise Conflict("Only successful payments can be refunded", code="NOT_REFUNDABLE")
        from apps.disputes.services import open_amount

        remaining = p.amount - p.amount_refunded - (open_amount(p) if p.livemode else 0)
        amt = remaining if amount is None else amount
        if amt <= 0 or amt > remaining:
            raise BilyonError("Refund amount must be between 1 and the unrefunded amount",
                              code="INVALID_REFUND_AMOUNT", detail={"refundable": remaining})
        r = Refund(payment=p, amount=amt, reason=reason[:140])
        if p.livemode:
            goes_to = (ledger.system(AccountKind.FUNDING, p.currency) if outside
                       else ledger.wallet(p.customer_id, p.currency))
            r.entry, _ = ledger.post_entry(
                kind="MERCHANT_REFUND", idempotency_key=f"mref:{p.id}:{Refund.objects.filter(payment=p).count()}",
                legs=[*partners.take_back(p, amt, goes_to), Leg(goes_to.id, amt, p.currency)],
                description=f"Refund {p.ref_id}", metadata=_meta(p, reason=reason, method=p.method))
        if outside:
            from apps.methods import services as methods

            r.status = Refund.Status.PENDING
            transaction.on_commit(lambda: methods.send_refund(r.id))
        r.save()
        p.amount_refunded += amt
        p.save(update_fields=["amount_refunded"])
        if not outside:
            _refund_done(r, p)
    return r


def _refund_done(r: Refund, p: Payment) -> None:
    webhooks.emit(p.merchant, "refund.succeeded", {**refund_out(r), "payment": webhooks.payment_payload(p)},
                  livemode=p.livemode)
    if p.livemode and p.customer_id:
        publish(p.customer_id, "refund.received", {"amount": r.amount, "currency": p.currency, "merchant": p.merchant.name,
                                                   "ref_id": p.ref_id, "reason": r.reason})


def finish_refund(refund_id: uuid.UUID, *, ok: bool, reference: str = "", why: str = "") -> Refund:
    """telebirr, M-PESA or the card bank answered. If they refused, the business gets its money back."""
    with transaction.atomic():
        pid = Refund.objects.filter(id=refund_id).values_list("payment_id", flat=True).get()
        p = Payment.objects.select_for_update(of=("self",)).select_related("merchant").get(id=pid)
        r = Refund.objects.select_for_update(of=("self",)).select_related("payment").get(id=refund_id)
        if r.status != Refund.Status.PENDING:
            return r
        r.provider_ref, r.failure_reason = reference[:64], "" if ok else why[:140]
        r.status = Refund.Status.SUCCEEDED if ok else Refund.Status.FAILED
        r.save(update_fields=["status", "provider_ref", "failure_reason"])
        if ok:
            _refund_done(r, p)
            return r
        p.amount_refunded -= r.amount
        p.save(update_fields=["amount_refunded"])
        if r.entry_id:  # undo exactly what the refund took, partner by partner
            back = {leg.account_id: -leg.amount for leg in r.entry.postings.all()}
            ledger.post_entry(kind="MERCHANT_REFUND_REVERSED", idempotency_key=f"mrefback:{r.id}",
                              legs=[Leg(acct, v, p.currency) for acct, v in back.items()],
                              description=f"Refund {p.ref_id}", metadata=_meta(p, reason=why, method=p.method))
            partners.undo_take_back(p, back)
        webhooks.emit(p.merchant, "refund.failed", {**refund_out(r), "payment": webhooks.payment_payload(p)},
                      livemode=p.livemode)
        publish(p.merchant.owner_id, "refund.failed", {"amount": r.amount, "currency": p.currency, "ref_id": p.ref_id,
                                                       "reason": why})
    return r


def refund_out(r: Refund) -> dict[str, Any]:
    return {"id": str(r.id), "payment_id": str(r.payment_id), "tx_ref": r.payment.tx_ref, "amount": r.amount,
            "currency": r.payment.currency, "reason": r.reason, "status": r.status.lower(),
            "failure_reason": r.failure_reason or None, "entry_id": str(r.entry_id) if r.entry_id else None,
            "livemode": r.payment.livemode, "created_at": r.created_at.isoformat()}


def payout(m: Merchant, amount: int, currency: str, idem: str) -> dict[str, Any]:
    """Move collected sales into the owner's personal wallet (instant settlement)."""
    with transaction.atomic():
        src = ledger.get_or_create_account(m.owner_id, AccountKind.MERCHANT_BALANCE, validate_currency(currency))
        dst = ledger.wallet(m.owner_id, currency)
        entry, created = ledger.transfer(source=src, destination=dst, amount=amount, kind="MERCHANT_PAYOUT",
                                         idempotency_key=f"mpayout:{m.id}:{idem}",
                                         metadata={"merchant": {"name": m.name, "short_code": m.short_code}})
        src.refresh_from_db(fields=["balance"])
        data = {"entry_id": str(entry.id), "amount": amount, "currency": src.currency, "balance": src.balance}
        if created:
            webhooks.emit(m, "payout.paid", data)
    return data


def listing(m: Merchant, status: str | None = None, q: str | None = None, limit: int = 50,
            before: str | None = None, livemode: bool = True) -> list[Payment]:
    rows = Payment.objects.select_related("merchant", "customer").filter(merchant=m, livemode=livemode)
    if status:
        rows = rows.filter(status=status.upper())
    if q:
        rows = rows.filter(Q(tx_ref__icontains=q) | Q(ref_id__icontains=q) | Q(customer__handle__icontains=q)
                           | Q(customer_phone__contains=q))
    if before:
        pivot = Payment.objects.filter(merchant=m, id=before).values_list("created_at", flat=True).first()
        if pivot:
            rows = rows.filter(created_at__lt=pivot)
    return list(rows.order_by("-created_at")[: max(1, min(limit, 200))])


def dashboard(m: Merchant, livemode: bool = True) -> dict[str, Any]:
    now = timezone.now()
    start_today = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    paid = Payment.objects.filter(merchant=m, livemode=livemode, status=Status.SUCCEEDED)
    since = start_today - timedelta(days=6)
    top = (paid.filter(paid_at__gte=since).values("currency").annotate(n=Count("id")).order_by("-n").first())
    currency = top["currency"] if top else "ETB"
    today = paid.filter(paid_at__gte=start_today, currency=currency).aggregate(n=Count("id"), v=Sum("amount"),
                                                                              f=Sum("fee"))
    days = {r["d"]: r for r in paid.filter(paid_at__gte=since, currency=currency).annotate(d=TruncDate("paid_at"))
            .values("d").annotate(v=Sum("amount"), n=Count("id"))}
    series = []
    for i in range(7):
        d = (since + timedelta(days=i)).date()
        r = days.get(d)
        series.append({"date": d.isoformat(), "volume": int(r["v"]) if r else 0, "count": int(r["n"]) if r else 0})
    if livemode:
        balances = [{"currency": a.currency, "balance": a.balance} for a in
                    ledger.balances(m.owner_id) if a.kind == AccountKind.MERCHANT_BALANCE]
    else:  # test balance = net of test sales minus test refunds (never real money)
        rows = paid.values("currency").annotate(v=Sum("amount"), f=Sum("fee"), r=Sum("amount_refunded"))
        balances = [{"currency": r["currency"], "balance": int(r["v"] - r["f"] - r["r"])} for r in rows]
    refunded = Refund.objects.filter(payment__merchant=m, payment__livemode=livemode, payment__currency=currency,
                                     created_at__gte=since).aggregate(v=Sum("amount"))["v"]
    customers = paid.filter(paid_at__gte=since).values("customer").distinct().count()
    return {"livemode": livemode,
            "merchant": {**merchant_public(m), "fee_bps": m.fee_bps, "status": m.status,
                         "created_at": m.created_at.isoformat(),
                         "qr_payload": f"bilyon://pay/merchant/{m.short_code}"},
            "balances": balances,
            "currency": currency,
            "today": {"count": today["n"] or 0, "volume": int(today["v"] or 0), "fees": int(today["f"] or 0)},
            "last_7_days": series, "refunded_7d": int(refunded or 0), "customers_7d": customers,
            "pending": Payment.objects.filter(merchant=m, livemode=livemode, status=Status.PENDING,
                                              expires_at__gt=now).count(),
            "to_charge": Payment.objects.filter(merchant=m, livemode=livemode, status=Status.AUTHORIZED).count()}


def simulate(payment_id: uuid.UUID, outcome: str) -> Payment:
    """Test mode only: complete a test payment as if a customer approved ("success") or declined it."""
    with transaction.atomic():
        p = Payment.objects.select_for_update(of=("self",)).select_related("merchant").filter(id=payment_id).first()
        if p is None:
            raise NotFound("Payment not found", code="PAYMENT_NOT_FOUND")
        if p.livemode:
            raise Forbidden("Only test-mode payments can be simulated", code="LIVE_PAYMENT")
        if p.status != Status.PENDING:
            raise Conflict(f"This payment is {p.status.lower()}", code="PAYMENT_NOT_PENDING",
                           detail={"status": p.status.lower()})
        if outcome == "success" and p.capture == Payment.Capture.MANUAL:
            _mark_held(p)
        elif outcome == "success":
            p.status, p.fee, p.paid_at = Status.SUCCEEDED, fee_for(p.amount, p.merchant.fee_bps), timezone.now()
            p.save(update_fields=["status", "fee", "paid_at"])
            webhooks.emit_payment(p, "payment.succeeded")
            payment_succeeded.send(sender=Payment, payment=p)
        else:
            p.status, p.failure_reason = Status.FAILED, "customer_declined"
            p.save(update_fields=["status", "failure_reason"])
            webhooks.emit_payment(p, "payment.failed")
    p.refresh_from_db()
    return p


def customers(m: Merchant, livemode: bool = True, q: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """Everyone who paid this business, with lifetime value (Stripe "Customers")."""
    rows = (Payment.objects.filter(merchant=m, livemode=livemode, status=Status.SUCCEEDED, customer__isnull=False)
            .values("customer__id", "customer__handle", "customer__display_name", "customer_phone", "currency")
            .annotate(n=Count("id"), v=Sum("amount"), r=Sum("amount_refunded"), last=models.Max("paid_at"))
            .order_by("-last"))
    if q:
        rows = rows.filter(Q(customer__handle__icontains=q) | Q(customer__display_name__icontains=q)
                           | Q(customer_phone__contains=q))
    return [{"id": str(r["customer__id"]), "handle": r["customer__handle"], "name": r["customer__display_name"],
             "phone": r["customer_phone"] or None, "currency": r["currency"], "payments": r["n"],
             "total": int(r["v"] or 0), "refunded": int(r["r"] or 0),
             "last_payment_at": r["last"].isoformat() if r["last"] else None} for r in rows[:limit]]
