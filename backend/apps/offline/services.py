"""Offline payments: server-signed allowances + device-signed COSE payment tokens.

Online, before going offline
  1. The phone makes a P-256 key in its security chip that only signs after a fingerprint / face match, and
     registers it (confirmed with the PIN, so a stolen session can't add an attacker's key).
  2. The person confirms how much to load. The server escrows it (wallet -> OFFLINE_RESERVE) and signs an allowance
     binding that key. Loads are capped per load and in total, count towards spending limits, and are closed while
     cooling off after a PIN reset.
  3. The phone also fetches a signed identity card (its name, verified by us, bound to its device key) and a signed
     list of blocked phones, both used when two phones touch with no signal (docs/TOUCH.md).
Offline
  4. The payer's chip signs a token with a strictly increasing `seq` and a random nonce, after biometrics.
  5. The payee's phone verifies both signatures with the cached server key.
Back online (either party syncs)
  6. The server verifies again and settles OFFLINE_RESERVE(payer) -> wallet(payee) or -> the shop's balance,
     exactly once.

Double-spend policy: first valid sync wins, bounded by the escrowed cap.
  same token again              -> DUPLICATE (idempotent success)
  same (allowance, seq), new body -> DOUBLE_SPEND: rejected, audited, device FROZEN
  re-used nonce                 -> NONCE_REPLAY: rejected, audited, frozen
  total would exceed the cap    -> CAP_EXCEEDED: rejected, audited, frozen
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts import deviceproof
from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u
from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound
from apps.fx.home import from_home, to_home
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountKind
from apps.offline.models import Device, OfflineAllowance, OfflineAuditLog, OfflineToken

ALLOWANCE_TYP = "bilyon.allowance"
TOKEN_TYP = "bilyon.offline-pay"
IDENTITY_TYP = "bilyon.identity"
BLOCKLIST_TYP = "bilyon.blocked"
CLOCK_SKEW = timedelta(minutes=5)


def sync_grace() -> timedelta:
    return timedelta(days=settings.BILYON["OFFLINE_SYNC_GRACE_DAYS"])


def register_device(user: Any, name: str, public_key_b64u: str, proof: str) -> Device:
    """`proof` is a signature by the new key itself: nobody can register a key they don't hold."""
    raw = deviceproof.require_possession(public_key_b64u,
                                         deviceproof.possession_text("offline", user.id, public_key_b64u), proof)
    kid = cose.kid_for(raw)
    if Device.objects.filter(kid=kid).exists():
        raise Conflict("Device key already registered", code="DEVICE_EXISTS")
    return Device.objects.create(user=user, name=name[:80], kid=kid, public_key=raw)


def device_for_key(user: Any, name: str, public_key_b64u: str, proof: str) -> Device:
    """The registered device for this key, registering it the first time."""
    existing = Device.objects.filter(user=user, kid=cose.kid_for(deviceproof.decode_key(public_key_b64u))).first()
    return existing or register_device(user, name, public_key_b64u, proof)


def outstanding(user_id: uuid.UUID) -> int:
    """Offline money that could still be spent, in the home currency."""
    rows = OfflineAllowance.objects.filter(user_id=user_id, status=OfflineAllowance.Status.ACTIVE,
                                           expires_at__gt=timezone.now()).values_list("currency", "cap_amount",
                                                                                      "spent_amount")
    return sum(to_home(cap - spent, ccy) for ccy, cap, spent in rows)


# --- identity cards and the block list -------------------------------------------------------------------------
def identity_cards(user: Any, device_key: bytes) -> list[dict[str, Any]]:
    """Who this phone may be paid as: the person, plus every shop whose till they may run. Each card is signed by us
    and tied to this phone's key, so the name a payer sees offline can't be made up."""
    from apps.merchants import team

    now = timezone.now().replace(microsecond=0)
    exp = now + timedelta(days=settings.BILYON["OFFLINE_IDENTITY_TTL_DAYS"])
    who = [("person", user.id, user.display_name, user.handle, user.kyc_level > 0, True)]
    who += [("business", m.id, m.name, m.short_code, m.verified_at is not None, m.owner_id == user.id)
            for m, role in team.businesses_for(user) if team.can(role, "accept") and m.status == "ACTIVE"]
    out = []
    for kind, pid, name, handle, verified, own in who:
        card = cose.server_signer().sign({
            "v": 1, "typ": IDENTITY_TYP, "pid": pid.bytes, "knd": kind, "nam": name[:60], "hdl": handle,
            "ver": verified, "dpk": device_key, "iat": int(now.timestamp()), "exp": int(exp.timestamp())})
        # `own`: paying it would be paying yourself. A barista may still buy lunch at the shop whose till they run.
        out.append({"kind": kind, "id": str(pid), "name": name, "handle": handle, "verified": verified, "own": own,
                    "card": b64u(card), "expires_at": exp.isoformat()})
    return out


BLOCKLIST_MAX = 5000


def blocklist() -> bytes:
    """Offline-money keys frozen for cheating or removed, and phones that lost their trust, as 8-byte prefixes. Phones
    refuse them even with no signal, for as long as the matching allowance or card could still look valid."""
    from apps.accounts.models import TrustedDevice

    cfg, now = settings.BILYON, timezone.now()
    window = now - timedelta(days=max(cfg["OFFLINE_IDENTITY_TTL_DAYS"], cfg["OFFLINE_ALLOWANCE_TTL_HOURS"] // 24 + 1))
    kids = list(Device.objects.exclude(status=Device.Status.ACTIVE).filter(
        allowances__expires_at__gt=now).values_list("kid", flat=True).distinct()[:BLOCKLIST_MAX])
    lost = [cose.kid_for(bytes(k)) for k in TrustedDevice.objects.filter(
        revoked_at__gt=window, public_key__isnull=False).values_list("public_key", flat=True)[:BLOCKLIST_MAX]]
    held = [cose.kid_for(bytes(k)) for k in TrustedDevice.objects.filter(
        user__frozen_at__isnull=False, revoked_at__isnull=True, public_key__isnull=False
        ).values_list("public_key", flat=True)[:BLOCKLIST_MAX]]
    packed = b"".join(sorted({bytes.fromhex(k)[:8] for k in (*kids, *lost, *held)}))
    return cose.server_signer().sign({"v": 1, "typ": BLOCKLIST_TYP, "ids": packed, "iat": int(now.timestamp()),
                                      "exp": int((now + timedelta(days=14)).timestamp())})


def sign_allowance(a: OfflineAllowance, device: Device) -> bytes:
    return cose.server_signer().sign({
        "v": 1, "typ": ALLOWANCE_TYP, "aid": a.id.bytes, "uid": a.user_id.bytes, "kid": device.kid,
        "dpk": bytes(device.public_key), "ccy": a.currency, "cap": a.cap_amount,
        "iat": int(a.issued_at.timestamp()), "exp": int(a.expires_at.timestamp()),
    })


def issue_allowance(user: Any, device_id: uuid.UUID, currency: str, cap: int,
                    idempotency_key: str) -> tuple[OfflineAllowance, bytes]:
    cfg = settings.BILYON
    currency = validate_currency(currency)
    top = from_home(cfg["OFFLINE_ALLOWANCE_MAX_MINOR"], currency)
    if not 0 < cap <= top:
        raise BilyonError("That's more than you can load for offline use at once", code="ALLOWANCE_LIMIT",
                          detail={"max": top, "currency": currency})
    # The wallet row serialises concurrent loads, so two at once can't both fit under the total.
    Account.objects.select_for_update().get(id=ledger.wallet(user.id, currency).id)
    held = outstanding(user.id)
    if held + to_home(cap, currency) > cfg["OFFLINE_TOTAL_MAX_MINOR"]:
        left = from_home(max(0, cfg["OFFLINE_TOTAL_MAX_MINOR"] - held), currency)
        raise BilyonError("You already have as much offline money as we allow. Spend some first.",
                          code="ALLOWANCE_TOTAL_LIMIT", detail={"remaining": left, "currency": currency})
    device = Device.objects.filter(id=device_id, user=user).first()
    if device is None:
        raise NotFound("Device not found", code="DEVICE_NOT_FOUND")
    if device.status != Device.Status.ACTIVE:
        raise Forbidden(f"Device is {device.status}", code="DEVICE_NOT_ACTIVE")
    entry, created = ledger.transfer(
        source=ledger.wallet(user.id, currency),
        destination=ledger.get_or_create_account(user.id, AccountKind.OFFLINE_RESERVE, currency),
        amount=cap, kind="OFFLINE_RESERVE", idempotency_key=f"allow:{user.id}:{idempotency_key}",
        metadata={"device_id": str(device.id)}, limit_payer=user.id)
    if created:
        now = timezone.now().replace(microsecond=0)
        allowance = OfflineAllowance.objects.create(
            device=device, user=user, currency=currency, cap_amount=cap, issued_at=now,
            expires_at=now + timedelta(hours=cfg["OFFLINE_ALLOWANCE_TTL_HOURS"]), reserve_entry=entry)
    else:
        allowance = OfflineAllowance.objects.get(reserve_entry=entry)
    return allowance, sign_allowance(allowance, device)


@dataclass
class SyncResult:
    token_hash: str
    status: str  # SETTLED | DUPLICATE | REJECTED
    reason: str | None = None
    amount: int | None = None
    currency: str | None = None
    entry_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}


class _Reject(Exception):
    def __init__(self, reason: str, *, audit: bool = True, freeze: bool = False,
                 detail: dict[str, Any] | None = None, allowance: OfflineAllowance | None = None) -> None:
        super().__init__(reason)
        self.reason, self.audit, self.freeze, self.allowance = reason, audit, freeze, allowance
        self.detail = detail or {}


def _require(cond: bool, reason: str, **kw: Any) -> None:
    if not cond:
        raise _Reject(reason, **kw)


def _settle_one(submitter: Any, allowance_cose: bytes, token_cose: bytes, token_hash: str) -> SyncResult:
    from apps.accounts.models import User
    from apps.merchants import team
    from apps.merchants.models import Merchant
    from apps.merchants.services import settle_touch

    try:
        ap = cose.server_signer().verify(allowance_cose)
    except cose.CoseError as exc:
        raise _Reject("BAD_ALLOWANCE_SIGNATURE", detail={"error": str(exc)}) from exc
    _require(ap.get("typ") == ALLOWANCE_TYP and ap.get("v") == 1, "BAD_ALLOWANCE")
    try:
        aid = uuid.UUID(bytes=ap["aid"])
    except Exception as exc:  # noqa: BLE001
        raise _Reject("BAD_ALLOWANCE") from exc

    allowance = OfflineAllowance.objects.select_for_update().filter(id=aid).first()
    _require(allowance is not None, "UNKNOWN_ALLOWANCE")
    assert allowance is not None
    device = allowance.device
    _require(ap.get("kid") == device.kid and ap.get("dpk") == bytes(device.public_key)
             and ap.get("cap") == allowance.cap_amount and ap.get("ccy") == allowance.currency,
             "ALLOWANCE_MISMATCH", allowance=allowance)

    try:
        header, tp = cose.verify1(token_cose, cose.load_public_key(bytes(device.public_key)))
    except cose.CoseError as exc:
        raise _Reject("BAD_TOKEN_SIGNATURE", allowance=allowance, detail={"error": str(exc)}) from exc
    _require(header.get(4) == device.kid.encode(), "BAD_TOKEN_KID", allowance=allowance)
    _require(tp.get("typ") == TOKEN_TYP and tp.get("v") == 1, "BAD_TOKEN", allowance=allowance)
    _require(tp.get("aid") == allowance.id.bytes, "TOKEN_ALLOWANCE_MISMATCH", allowance=allowance)
    seq, amount, nonce = tp.get("seq"), tp.get("amt"), tp.get("nonce")
    _require(isinstance(seq, int) and seq >= 1, "BAD_SEQ", allowance=allowance)
    _require(isinstance(amount, int) and amount > 0, "BAD_AMOUNT", allowance=allowance)
    _require(isinstance(nonce, bytes) and len(nonce) == 16, "BAD_NONCE", allowance=allowance)
    _require(tp.get("ccy") == allowance.currency, "CURRENCY_MISMATCH", allowance=allowance)
    try:
        payee_id = uuid.UUID(bytes=tp["payee"])
    except Exception as exc:  # noqa: BLE001
        raise _Reject("BAD_PAYEE", allowance=allowance) from exc
    # The payee is a person or a shop's till.
    shop = Merchant.objects.select_related("owner").filter(id=payee_id).first()
    owner_id = shop.owner_id if shop else payee_id
    _require(owner_id != allowance.user_id, "SELF_PAYMENT", allowance=allowance)
    party = submitter.id in (owner_id, allowance.user_id) or (
        shop is not None and team.can(team.role_of(submitter, shop), "accept"))
    _require(party, "NOT_A_PARTY", allowance=allowance, audit=False)
    _require(User.objects.filter(id=owner_id).exists(), "UNKNOWN_PAYEE", allowance=allowance)

    prior = OfflineToken.objects.filter(token_hash=token_hash).first()
    if prior is not None:
        return SyncResult(token_hash, "DUPLICATE", amount=prior.amount, currency=prior.currency,
                          entry_id=str(prior.entry_id))

    clash = OfflineToken.objects.filter(allowance=allowance, seq=seq).first()
    _require(clash is None, "DOUBLE_SPEND", freeze=True, allowance=allowance,
             detail={"seq": seq, "settled_token_hash": clash.token_hash if clash else None})
    _require(not OfflineToken.objects.filter(nonce=nonce).exists(), "NONCE_REPLAY", freeze=True,
             allowance=allowance)

    iat = datetime.fromtimestamp(int(tp.get("iat", 0)), UTC)
    _require(allowance.issued_at - CLOCK_SKEW <= iat <= allowance.expires_at, "OUTSIDE_ALLOWANCE_WINDOW",
             allowance=allowance, detail={"iat": iat.isoformat()})
    _require(allowance.status == OfflineAllowance.Status.ACTIVE, "ALLOWANCE_RELEASED", allowance=allowance)
    _require(allowance.spent_amount + amount <= allowance.cap_amount, "CAP_EXCEEDED", freeze=True,
             allowance=allowance, detail={"spent": allowance.spent_amount, "cap": allowance.cap_amount,
                                          "amount": amount})

    source = ledger.get_or_create_account(allowance.user_id, AccountKind.OFFLINE_RESERVE, allowance.currency)
    sale = None
    if shop is not None:
        _require(shop.status == Merchant.Status.ACTIVE, "PAYEE_SUSPENDED", allowance=allowance)
        order = tp.get("oid")
        sale = settle_touch(shop, allowance.user, source=source, amount=amount, currency=allowance.currency,
                            token_hash=token_hash, order_id=uuid.UUID(bytes=order) if isinstance(order, bytes)
                            and len(order) == 16 else None)
        entry = sale.entry
    else:
        entry, _ = ledger.transfer(
            source=source, destination=ledger.wallet(payee_id, allowance.currency), amount=amount,
            kind="OFFLINE_SETTLE", idempotency_key=f"offline:{token_hash}",
            metadata={"allowance_id": str(allowance.id), "seq": seq})
    allowance.spent_amount += amount
    allowance.max_seq_seen = max(allowance.max_seq_seen, seq)
    allowance.save(update_fields=["spent_amount", "max_seq_seen"])
    OfflineToken.objects.create(allowance=allowance, seq=seq, nonce=nonce, payee_id=owner_id, amount=amount,
                                merchant_payment=sale,
                                currency=allowance.currency, token_hash=token_hash, raw=token_cose, issued_at=iat,
                                submitted_by=submitter, entry=entry)
    return SyncResult(token_hash, "SETTLED", amount=amount, currency=allowance.currency, entry_id=str(entry.id))


def _audit(submitter: Any, token_hash: str, rej: _Reject) -> None:
    a = rej.allowance
    if rej.audit:
        OfflineAuditLog.objects.create(allowance=a, device_id=a.device_id if a else None, event=rej.reason,
                                       token_hash=token_hash, submitted_by=submitter, detail=rej.detail)
    if rej.freeze and a is not None:
        if Device.objects.filter(id=a.device_id, status=Device.Status.ACTIVE).update(status=Device.Status.FROZEN):
            from apps.accounts.security import record
            from apps.compliance.models import RiskCase

            record(a.user, "DEVICE_FROZEN", reason=rej.reason, device_id=str(a.device_id))
            RiskCase.objects.create(user=a.user, amount=rej.detail.get("amount") or 0, currency=a.currency,
                                    rule=f"offline_{rej.reason.lower()}", decision="BLOCK", score=95,
                                    detail={"allowance": str(a.id), "token": token_hash[:16]})


def _sort_key(bundle: tuple[bytes, bytes]) -> tuple[bytes, int]:
    try:
        _, _, p, _, _ = cose.parse_sign1(bundle[1])
        return (p.get("aid", b""), int(p.get("seq", 0)))
    except Exception:  # noqa: BLE001
        return (b"", 0)


def sync_tokens(submitter: Any, bundles: list[tuple[bytes, bytes]]) -> list[SyncResult]:
    """Each bundle settles in its own SAVEPOINT, in (allowance, seq) order, so one bad token never blocks the
    others and honest sequences settle deterministically. A concurrent sync that wins the race on a unique
    constraint is re-evaluated once (and then reported as DUPLICATE or DOUBLE_SPEND)."""
    results: list[SyncResult] = []
    with transaction.atomic():
        for allowance_cose, token_cose in sorted(bundles, key=_sort_key):
            token_hash = hashlib.sha256(token_cose).hexdigest()
            for attempt in (1, 2):
                try:
                    with transaction.atomic():
                        results.append(_settle_one(submitter, allowance_cose, token_cose, token_hash))
                    break
                except _Reject as rej:
                    _audit(submitter, token_hash, rej)
                    results.append(SyncResult(token_hash, "REJECTED", reason=rej.reason))
                    break
                except IntegrityError:
                    if attempt == 2:
                        raise
    return results


def release_allowance(allowance: OfflineAllowance, *, now: datetime | None = None) -> int:
    """Return unspent reserve once no more tokens can legitimately arrive (expiry + sync grace)."""
    now = now or timezone.now()
    if allowance.status != OfflineAllowance.Status.ACTIVE:
        return 0
    if now < allowance.expires_at + sync_grace():
        raise BilyonError("Allowance still within its sync grace period", code="ALLOWANCE_NOT_RELEASABLE",
                          detail={"releasable_at": (allowance.expires_at + sync_grace()).isoformat()})
    remaining = allowance.cap_amount - allowance.spent_amount
    allowance.status = OfflineAllowance.Status.RELEASED
    if remaining > 0:
        entry, _ = ledger.transfer(
            source=ledger.get_or_create_account(allowance.user_id, AccountKind.OFFLINE_RESERVE, allowance.currency),
            destination=ledger.wallet(allowance.user_id, allowance.currency), amount=remaining,
            kind="OFFLINE_RELEASE", idempotency_key=f"release:{allowance.id}")
        allowance.release_entry = entry
    allowance.save(update_fields=["status", "release_entry"])
    return remaining


def sweep_releasable(now: datetime | None = None) -> int:
    now = now or timezone.now()
    with transaction.atomic():
        rows = list(OfflineAllowance.objects.select_for_update(skip_locked=True).filter(
            status=OfflineAllowance.Status.ACTIVE, expires_at__lt=now - sync_grace()))
        for a in rows:
            release_allowance(a, now=now)
    return len(rows)


def new_nonce() -> bytes:
    return secrets.token_bytes(16)
