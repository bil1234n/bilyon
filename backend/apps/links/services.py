"""Self-destructing one-time payment links.

Creating a link escrows the amount (wallet -> LINK_ESCROW). The URL carries a 256-bit secret in the fragment
(never sent to web servers or written to logs); only SHA-256(secret) is stored. A claim, an expiry sweep or a
cancel atomically moves the funds and wipes the hash, so the URL can never work again.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.phone import normalize_phone, send_sms
from apps.core.crypto.tokens import b64u, b64u_decode
from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, Forbidden, Gone, NotFound
from apps.core.throttle import hit
from apps.ledger import services as ledger
from apps.ledger.models import AccountKind
from apps.links.models import PaymentLink


def create_link(user, amount: int, currency: str, ttl_seconds: int, memo: str,  # type: ignore[no-untyped-def]
                idempotency_key: str, to_phone: str = "") -> tuple[PaymentLink, str]:
    """Inside an atomic block. Returns (link, secret); the secret is never stored. With `to_phone` the link goes out by
    SMS and only that number's owner can take the money."""
    cfg = settings.BILYON
    currency = validate_currency(currency)
    if to_phone:
        to_phone = normalize_phone(to_phone)
        if to_phone == user.phone:
            raise BilyonError("That's your own number", code="SELF_TRANSFER")
        if User.objects.filter(phone=to_phone, is_active=True).exists():
            raise BilyonError("They already have Bilyon. Send it to them directly.", code="ALREADY_REGISTERED")
        hit(f"invite:{user.id}", cfg["INVITES_PER_DAY"], 86400, "You've sent a lot of invitations today. Try tomorrow.")
    if not 60 <= ttl_seconds <= cfg["DEEPLINK_MAX_TTL_SECONDS"]:
        raise BilyonError(f"ttl_seconds must be 60..{cfg['DEEPLINK_MAX_TTL_SECONDS']}", code="INVALID_TTL")
    entry, _ = ledger.transfer(source=ledger.wallet(user.id, currency),
                               destination=ledger.get_or_create_account(user.id, AccountKind.LINK_ESCROW, currency),
                               amount=amount, kind="LINK_ESCROW", idempotency_key=f"link:{user.id}:{idempotency_key}",
                               limit_payer=user.id)
    secret = secrets.token_bytes(32)
    link = PaymentLink.objects.create(creator=user, secret_hash=hashlib.sha256(secret).digest(), amount=amount,
                                      currency=currency, memo=memo[:140], escrow_entry=entry,
                                      to_phone=to_phone, expires_at=timezone.now() + timedelta(seconds=ttl_seconds))
    text = b64u(secret)
    if to_phone:
        days = max(1, round(ttl_seconds / 86400))
        unit = "birr" if currency == "ETB" else currency
        body = (f"{user.display_name} sent you {amount / 100:,.2f} {unit} on Bilyon. Join with this number to get it: "
                f"{link_urls(link, text)['url']} After {days} days it goes back.")
        transaction.on_commit(lambda: send_sms(to_phone, body))
    return link, text


def link_urls(link: PaymentLink, secret: str) -> dict[str, str]:
    base = settings.BILYON["DEEPLINK_BASE_URL"].rstrip("/")
    return {"url": f"{base}/{link.id}#{secret}", "app_url": f"bilyon://claim/{link.id}#{secret}"}


def _refund(link: PaymentLink, status: str) -> None:
    entry, _ = ledger.transfer(
        source=ledger.get_or_create_account(link.creator_id, AccountKind.LINK_ESCROW, link.currency),
        destination=ledger.wallet(link.creator_id, link.currency), amount=link.amount, kind="LINK_REFUND",
        idempotency_key=f"link-refund:{link.id}")
    link.status, link.secret_hash, link.settle_entry = status, None, entry
    link.save(update_fields=["status", "secret_hash", "settle_entry"])


def expire_if_due(link_id: uuid.UUID) -> None:
    """Own transaction, so an expired link is refunded even though the claim that noticed it fails."""
    with transaction.atomic():
        link = PaymentLink.objects.select_for_update().filter(id=link_id, status=PaymentLink.Status.ACTIVE,
                                                              expires_at__lte=timezone.now()).first()
        if link:
            _refund(link, PaymentLink.Status.EXPIRED)


def peek(link_id: uuid.UUID, secret: str) -> PaymentLink:
    """Who sent it and how much, for whoever holds the whole link. One answer for every way of being wrong."""
    hit(f"peek:{link_id}", 30, 3600)
    link = PaymentLink.objects.select_related("creator").filter(id=link_id, status=PaymentLink.Status.ACTIVE,
                                                                expires_at__gt=timezone.now()).first()
    try:
        ok = link is not None and hmac.compare_digest(hashlib.sha256(b64u_decode(secret)).digest(),
                                                      bytes(link.secret_hash or b""))
    except Exception:  # noqa: BLE001 - not even base64
        ok = False
    if link is None or not ok:
        raise NotFound("This link can't be used any more", code="LINK_GONE")
    return link


def claim(user, link_id: uuid.UUID, secret: str) -> PaymentLink:  # type: ignore[no-untyped-def]
    expire_if_due(link_id)
    with transaction.atomic():
        link = PaymentLink.objects.select_for_update().filter(id=link_id).first()
        if link is None:
            raise NotFound("Link not found", code="LINK_NOT_FOUND")
        if link.status == PaymentLink.Status.EXPIRED:
            raise Gone("This link has expired", code="LINK_EXPIRED")
        if link.status != PaymentLink.Status.ACTIVE or link.secret_hash is None:
            raise Gone("This link has already self-destructed", code="LINK_DESTROYED")
        try:
            presented = hashlib.sha256(b64u_decode(secret)).digest()
        except Exception as exc:  # noqa: BLE001
            raise Forbidden("Invalid link secret", code="LINK_SECRET_INVALID") from exc
        if not hmac.compare_digest(presented, bytes(link.secret_hash)):
            raise Forbidden("Invalid link secret", code="LINK_SECRET_INVALID")
        if user.id == link.creator_id:
            raise BilyonError("Use cancel to reclaim your own link", code="LINK_SELF_CLAIM")
        if link.to_phone and link.to_phone != user.phone:
            raise Forbidden("This money was sent to a different phone number", code="LINK_NOT_FOR_YOU")
        _pay_out(link, user)
    return link


def _pay_out(link: PaymentLink, user) -> None:  # type: ignore[no-untyped-def]
    entry, _ = ledger.transfer(
        source=ledger.get_or_create_account(link.creator_id, AccountKind.LINK_ESCROW, link.currency),
        destination=ledger.wallet(user.id, link.currency), amount=link.amount, kind="LINK_CLAIM",
        idempotency_key=f"link-claim:{link.id}")
    link.status, link.secret_hash, link.claimed_by = PaymentLink.Status.CLAIMED, None, user
    link.claimed_at, link.settle_entry = timezone.now(), entry
    link.save(update_fields=["status", "secret_hash", "claimed_by", "claimed_at", "settle_entry"])


def claim_waiting(user) -> int:  # type: ignore[no-untyped-def]
    """Money that was sent to this number before its owner joined. Call inside an atomic block, right after the number
    has been proven by SMS."""
    if not user.phone:
        return 0
    rows = list(PaymentLink.objects.select_for_update().filter(
        to_phone=user.phone, status=PaymentLink.Status.ACTIVE, expires_at__gt=timezone.now()
        ).exclude(creator_id=user.id))
    for link in rows:
        _pay_out(link, user)
    return len(rows)


@transaction.atomic
def cancel(user, link_id: uuid.UUID) -> PaymentLink:  # type: ignore[no-untyped-def]
    link = PaymentLink.objects.select_for_update().filter(id=link_id, creator=user).first()
    if link is None:
        raise NotFound("Link not found", code="LINK_NOT_FOUND")
    if link.status != PaymentLink.Status.ACTIVE:
        raise Gone("Link is no longer active", code="LINK_DESTROYED")
    _refund(link, PaymentLink.Status.CANCELLED)
    return link


def sweep_expired(now: datetime | None = None) -> int:
    now = now or timezone.now()
    with transaction.atomic():
        rows = list(PaymentLink.objects.select_for_update(skip_locked=True).filter(
            status=PaymentLink.Status.ACTIVE, expires_at__lte=now))
        for link in rows:
            _refund(link, PaymentLink.Status.EXPIRED)
    return len(rows)
