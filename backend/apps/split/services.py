"""Shake to Split: group near-simultaneous shakes from nearby devices into one bill split.

A shake joins an OPEN group whose window [anchor, anchor + window] contains its skew-corrected time and whose
geohash is the same cell or one of the 8 neighbours; otherwise it anchors a new group. Grouping is serialised
with transaction-scoped advisory locks over the coarse (precision-5) cells covering that neighbourhood, so two
friends shaking at the same instant can never create two groups. At close, the bill holder is owed an equal
share from every other member; remainder minor units are absorbed by the bill holder.
"""
from __future__ import annotations

import time
import uuid
import zlib
from typing import Any

from django.conf import settings
from django.db import connection, transaction

from apps.core import geo
from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, Conflict, Forbidden, NotFound
from apps.ledger import services as ledger
from apps.split.models import SplitGroup, SplitMember

LOCK_NAMESPACE = 0x5B11  # advisory-lock namespace for split grouping


def now_ms() -> int:
    return int(time.time() * 1000)


def split_shares(total: int, member_ids: list[uuid.UUID], payer_id: uuid.UUID) -> dict[uuid.UUID, int]:
    if total <= 0 or not member_ids:
        raise BilyonError("Invalid split", code="SPLIT_INVALID")
    base, rem = divmod(total, len(member_ids))
    shares = {m: base for m in member_ids}
    shares[payer_id] += rem
    return shares


def _lock_neighbourhood(cells: set[str]) -> None:
    keys = sorted({zlib.crc32(c[:5].encode()) & 0x7FFFFFFF for c in cells})  # sorted: deadlock-free
    with connection.cursor() as cur:
        for k in keys:
            cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", [LOCK_NAMESPACE, k])


@transaction.atomic
def record_shake(user: Any, *, client_ts_ms: int, clock_offset_ms: int, lat: float | None, lon: float | None,
                 geohash: str | None, total_amount: int | None, currency: str | None,
                 server_now_ms: int | None = None) -> SplitGroup:
    cfg = settings.BILYON
    server_now = server_now_ms if server_now_ms is not None else now_ms()
    event_ts = client_ts_ms + clock_offset_ms
    if abs(event_ts - server_now) > cfg["SHAKE_MAX_CLOCK_SKEW_MS"]:
        raise BilyonError("Shake timestamp too far from server time; resync clock", code="SHAKE_CLOCK_SKEW",
                          detail={"skew_ms": event_ts - server_now})
    precision = cfg["SHAKE_GEOHASH_PRECISION"]
    if lat is not None and lon is not None:
        try:
            gh = geo.encode(lat, lon, precision)
        except ValueError as exc:
            raise BilyonError(str(exc), code="SHAKE_BAD_LOCATION") from exc
    elif geohash:
        if len(geohash) < precision:
            raise BilyonError("Geohash too coarse", code="SHAKE_BAD_LOCATION")
        gh = geohash[:precision].lower()
        try:
            geo.decode(gh)
        except ValueError as exc:
            raise BilyonError(str(exc), code="SHAKE_BAD_LOCATION") from exc
    else:
        raise BilyonError("Location required", code="SHAKE_BAD_LOCATION")
    if total_amount is not None:
        if total_amount <= 0 or not currency:
            raise BilyonError("total_amount and currency go together", code="SPLIT_INVALID")
        currency = validate_currency(currency)

    cells = geo.neighbours(gh)
    _lock_neighbourhood(cells)
    window = cfg["SHAKE_WINDOW_MS"]
    candidates = list(SplitGroup.objects.select_for_update().filter(
        status=SplitGroup.Status.OPEN, geohash__in=cells, anchor_ts_ms__lte=event_ts + window,
        closes_at_ms__gte=event_ts))
    group = min(candidates, key=lambda g: abs(g.anchor_ts_ms - event_ts), default=None)
    if group is None:
        group = SplitGroup.objects.create(geohash=gh, anchor_ts_ms=event_ts, closes_at_ms=event_ts + window)
    SplitMember.objects.get_or_create(group=group, user=user, defaults={"event_ts_ms": event_ts, "geohash": gh})
    if total_amount is not None:
        if group.payer_id not in (None, user.id):
            raise Conflict("Another member already holds the bill in this split", code="SPLIT_PAYER_EXISTS")
        group.payer, group.total_amount, group.currency = user, total_amount, currency
        group.save(update_fields=["payer", "total_amount", "currency"])
    return group


def _finalize_if_due(group: SplitGroup, members: list[SplitMember], server_now_ms: int | None) -> None:
    now = server_now_ms if server_now_ms is not None else now_ms()
    if group.status != SplitGroup.Status.OPEN or now < group.closes_at_ms:
        return
    if group.payer_id is None or group.total_amount is None or len(members) < 2:
        group.status = SplitGroup.Status.CANCELLED
        group.save(update_fields=["status"])
        return
    shares = split_shares(group.total_amount, [m.user_id for m in members], group.payer_id)
    for m in members:
        m.share_amount = shares[m.user_id]
    SplitMember.objects.bulk_update(members, ["share_amount"])
    group.status = SplitGroup.Status.CLOSED
    group.save(update_fields=["status"])


def get_group(group_id: uuid.UUID, user: Any, server_now_ms: int | None = None
              ) -> tuple[SplitGroup, list[SplitMember]]:
    """Inside an atomic block: row-locks the group so finalisation and payments cannot race."""
    group = SplitGroup.objects.select_for_update().filter(id=group_id).first()
    if group is None:
        raise NotFound("Split not found", code="SPLIT_NOT_FOUND")
    members = list(group.members.select_related("user"))
    if user.id not in {m.user_id for m in members}:
        raise Forbidden("Not a member of this split", code="SPLIT_FORBIDDEN")
    _finalize_if_due(group, members, server_now_ms)
    return group, members


@transaction.atomic
def view_group(group_id: uuid.UUID, user: Any, server_now_ms: int | None = None) -> dict[str, Any]:
    group, members = get_group(group_id, user, server_now_ms)
    return {
        "id": str(group.id), "status": group.status, "geohash": group.geohash, "closes_at_ms": group.closes_at_ms,
        "payer": group.payer.handle if group.payer_id else None, "total_amount": group.total_amount,
        "currency": group.currency,
        "members": [{"handle": m.user.handle, "name": m.user.display_name, "share_amount": m.share_amount,
                     "paid": m.paid_entry_id is not None} for m in members],
    }


@transaction.atomic
def pay_share(group_id: uuid.UUID, user: Any, step_up_token: str | None = None) -> SplitMember:
    from apps.core.stepup import require_step_up

    group, members = get_group(group_id, user)
    if group.status == SplitGroup.Status.OPEN:
        raise Conflict("Split window still open", code="SPLIT_OPEN")
    if group.status != SplitGroup.Status.CLOSED:
        raise Conflict("Split was cancelled", code="SPLIT_CANCELLED")
    if user.id == group.payer_id:
        raise BilyonError("Bill holder does not pay themselves", code="SPLIT_SELF")
    me = next(m for m in members if m.user_id == user.id)
    if me.paid_entry_id:
        return me
    assert group.payer_id and group.currency and me.share_amount
    require_step_up(user, me.share_amount, {"type": "split", "group_id": str(group.id), "amount": me.share_amount,
                                            "currency": group.currency}, step_up_token, force=True)
    entry, _ = ledger.transfer(source=ledger.wallet(user.id, group.currency),
                               destination=ledger.wallet(group.payer_id, group.currency), amount=me.share_amount,
                               kind="SPLIT_PAYMENT", idempotency_key=f"split:{group.id}:{user.id}",
                               metadata={"split_id": str(group.id)}, limit_payer=user.id)
    me.paid_entry = entry
    me.save(update_fields=["paid_entry"])
    return me
