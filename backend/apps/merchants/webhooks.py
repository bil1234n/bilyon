"""Signed webhooks with retries (Stripe-style signing, Chapa-style callback URL).

Every merchant-facing state change creates a WebhookEvent and one delivery per subscribed endpoint, plus a
GET to the payment's `callback_url` when it reaches a final state. Deliveries are sent by the worker
(`manage.py bilyon_webhooks --loop`, or `bilyon_sweep`), never inside a payment transaction, so a slow merchant
server cannot slow down or roll back a payment.

Signature header (verify it before trusting a webhook):

    Bilyon-Signature: t=1733212345,v1=<hex HMAC-SHA256(endpoint_secret, f"{t}.{raw_body}")>

Reject if the HMAC differs (constant-time compare) or `t` is older than 5 minutes (replay protection).
Retries: after 1 min, 5 min, 30 min, 2 h, 6 h, 12 h and 24 h (8 attempts in total), then FAILED; a delivery
can be retried by hand from the dashboard. A 2xx answer within the timeout is success.

SSRF protection (apps/core/nethttp.py): https only, public addresses only, and we connect to the very address we
checked, so a name that changes in between gains nothing (`BILYON_WEBHOOK_ALLOW_PRIVATE` relaxes this for local
development only). Signing secrets are encrypted at rest.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode, urlparse

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core import nethttp
from apps.core.errors import BilyonError
from apps.merchants.models import Merchant, Payment, WebhookDelivery, WebhookEndpoint, WebhookEvent

log = logging.getLogger("bilyon.webhooks")
BACKOFF = [60, 300, 1800, 7200, 21600, 43200, 86400]
MAX_ATTEMPTS = len(BACKOFF) + 1
EVENT_TYPES = ["payment.succeeded", "payment.failed", "payment.cancelled", "payment.expired", "payment.authorized",
               "refund.succeeded", "refund.failed", "share.received", "bulk_payout.completed",
               "payout.paid", "invoice.sent", "invoice.paid", "invoice.voided", "subscription.created",
               "subscription.renewed", "subscription.past_due", "subscription.canceled",
               "payout.created", "payout.failed", "dispute.created",
               "dispute.updated", "dispute.closed", "test.ping"]
TOLERANCE_SECONDS = 300

Transport = Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, str]]


def _httpx_transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
                     ) -> tuple[int, str]:
    code, text = nethttp.fetch(method, url, headers=headers, body=body, timeout=timeout,
                               allow_private=settings.BILYON["WEBHOOK_ALLOW_PRIVATE"])
    return code, text[:200].decode(errors="replace")


_transport: Transport = _httpx_transport


def set_transport(fn: Transport | None) -> None:
    """Tests inject a fake transport; production uses httpx."""
    global _transport
    _transport = fn or _httpx_transport


# --- signing ----------------------------------------------------------------------------------------------------
def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(24)


def sign(secret: str, body: bytes, ts: int | None = None) -> str:
    t = int(ts if ts is not None else time.time())
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


def verify_signature(secret: str, body: bytes, header: str, now: float | None = None) -> bool:
    """Reference verifier, the same logic merchants should run (also used by the tests)."""
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        t = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs((now or time.time()) - t) > TOLERANCE_SECONDS:
        return False
    expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts.get("v1", ""))


# --- URL safety -------------------------------------------------------------------------------------------------
def validate_url(url: str) -> str:
    p = urlparse(url)
    allow_private = settings.BILYON["WEBHOOK_ALLOW_PRIVATE"]
    if p.scheme not in ({"https", "http"} if allow_private else {"https"}) or not p.hostname:
        raise BilyonError("Webhook URL must be an https:// URL", code="WEBHOOK_URL_INVALID")
    if p.username or p.password:
        raise BilyonError("Webhook URL must not contain credentials", code="WEBHOOK_URL_INVALID")
    return url


# --- events -----------------------------------------------------------------------------------------------------
def payment_payload(p: Payment) -> dict[str, Any]:
    shares = list(p.shares.select_related("partner__business").order_by("id"))
    return {"id": str(p.id), "livemode": p.livemode, "tx_ref": p.tx_ref, "ref_id": p.ref_id,
            "status": p.status.lower(), "amount": p.amount, "currency": p.currency, "fee": p.fee,
            "net": p.amount - p.fee - sum(s.amount for s in shares),
            "amount_refunded": p.amount_refunded, "channel": p.channel.lower(),
            "method": p.method, "payer": p.payer_label or None, "capture": p.capture,
            "authorized_amount": p.authorized_amount,
            "capture_before": p.capture_before.isoformat() if p.capture_before else None,
            "shares": [{"partner": str(s.partner_id), "business": s.partner.business.name, "amount": s.amount,
                        "returned": s.returned} for s in shares],
            "customer": {"handle": p.customer.handle, "name": p.customer.display_name,
                         "phone": p.customer_phone or None} if p.customer_id else None,
            "title": p.title, "description": p.description, "metadata": p.metadata,
            "failure_reason": p.failure_reason or None,
            "created_at": p.created_at.isoformat(), "paid_at": p.paid_at.isoformat() if p.paid_at else None}


def emit(merchant: Merchant, type_: str, data: dict[str, Any], callback: Payment | None = None,
         livemode: bool = True) -> WebhookEvent:
    """Record an event and queue its deliveries. Call inside the transaction that made the change, so an
    event exists if and only if the change committed. Test-mode events only reach test-mode endpoints."""
    ev = WebhookEvent.objects.create(merchant=merchant, livemode=livemode, type=type_,
                                     payload={"type": type_, "livemode": livemode, "data": data})
    now = timezone.now()
    for ep in WebhookEndpoint.objects.filter(merchant=merchant, livemode=livemode, active=True):
        if not ep.events or type_ in ep.events:
            WebhookDelivery.objects.create(event=ev, endpoint=ep, url=ep.url, next_attempt_at=now)
    if callback is not None and callback.callback_url:
        q = urlencode({"trx_ref": callback.tx_ref, "ref_id": callback.ref_id, "status": callback.status.lower()})
        sep = "&" if "?" in callback.callback_url else "?"
        WebhookDelivery.objects.create(event=ev, kind=WebhookDelivery.Kind.CALLBACK,
                                       url=f"{callback.callback_url}{sep}{q}", next_attempt_at=now)
    return ev


def emit_payment(p: Payment, type_: str) -> WebhookEvent:
    return emit(p.merchant, type_, payment_payload(p), callback=p, livemode=p.livemode)


# --- delivery ---------------------------------------------------------------------------------------------------
def _attempt(d: WebhookDelivery) -> None:
    cfg = settings.BILYON
    started = time.monotonic()
    code: int | None = None
    error = ""
    try:
        headers = {"User-Agent": "Bilyon-Webhooks/1.0", "Bilyon-Event-Id": str(d.event_id),
                   "Bilyon-Event-Type": d.event.type}
        if d.kind == WebhookDelivery.Kind.WEBHOOK:
            body = json.dumps({"id": str(d.event_id), "created_at": d.event.created_at.isoformat(),
                               **d.event.payload}, separators=(",", ":"), sort_keys=True).encode()
            secret = d.endpoint.signing_secret if d.endpoint else ""
            headers.update({"Content-Type": "application/json", "Bilyon-Signature": sign(secret, body)})
            code, _ = _transport("POST", d.url, headers, body, cfg["WEBHOOK_TIMEOUT_SECONDS"])
        else:
            code, _ = _transport("GET", d.url, headers, None, cfg["WEBHOOK_TIMEOUT_SECONDS"])
        ok = 200 <= code < 300
        if not ok:
            error = f"HTTP {code}"
    except Exception as exc:  # noqa: BLE001 - any network failure is a retryable delivery failure
        ok, error = False, str(exc)[:200]
    d.attempts += 1
    d.last_attempt_at = timezone.now()
    d.last_status_code = code
    d.last_error = error
    d.last_duration_ms = int((time.monotonic() - started) * 1000)
    if ok:
        d.status, d.next_attempt_at = WebhookDelivery.Status.SUCCEEDED, None
    elif d.attempts >= MAX_ATTEMPTS:
        d.status, d.next_attempt_at = WebhookDelivery.Status.FAILED, None
    else:
        d.next_attempt_at = timezone.now() + timedelta(seconds=BACKOFF[d.attempts - 1])
    d.save()


def deliver_due(limit: int = 100) -> int:
    """Send every delivery whose time has come. Rows are claimed with SKIP LOCKED, so several workers can run
    side by side without double-sending."""
    sent = 0
    while sent < limit:
        with transaction.atomic():
            d = (WebhookDelivery.objects.select_for_update(skip_locked=True, of=("self",))
                 .select_related("event", "endpoint")
                 .filter(status=WebhookDelivery.Status.PENDING, next_attempt_at__lte=timezone.now())
                 .order_by("next_attempt_at").first())
            if d is None:
                break
            _attempt(d)
        sent += 1
    return sent


def retry(d: WebhookDelivery) -> WebhookDelivery:
    d.status, d.next_attempt_at = WebhookDelivery.Status.PENDING, timezone.now()
    if d.attempts >= MAX_ATTEMPTS:
        d.attempts = MAX_ATTEMPTS - 1  # one more try
    d.save(update_fields=["status", "next_attempt_at", "attempts"])
    return d


def delivery_out(d: WebhookDelivery) -> dict[str, Any]:
    return {"id": d.id, "event_id": str(d.event_id), "event_type": d.event.type, "kind": d.kind.lower(),
            "url": d.url, "status": d.status.lower(), "attempts": d.attempts,
            "last_status_code": d.last_status_code, "last_error": d.last_error or None,
            "last_duration_ms": d.last_duration_ms,
            "next_attempt_at": d.next_attempt_at.isoformat() if d.next_attempt_at else None,
            "created_at": d.created_at.isoformat()}


def endpoint_out(ep: WebhookEndpoint, reveal_secret: bool = False) -> dict[str, Any]:
    out = {"id": str(ep.id), "livemode": ep.livemode, "url": ep.url, "events": ep.events, "active": ep.active,
           "created_at": ep.created_at.isoformat(), "secret_hint": ep.signing_secret[:10] + "…"}
    if reveal_secret:
        out["secret"] = ep.signing_secret
    return out
