"""Gesture rooms (Flick / Throw, Proximity Grab / Drop) - synchronous, transactional state machine.

    CREATED --LOCKED(thrower)--> LOCKED --FLICKED(thrower)--> FLICKED --(server)--> IN_FLIGHT
    IN_FLIGHT --CAUGHT(receiver)--> CAUGHT        (funds settle atomically, exactly once)
    any non-terminal --ABORTED(either party | server)--> ABORTED

Two ways to aim. Phones with a distance chip send how far and in which direction the other phone is. On every other
phone the payer aims by name: the person's phone is told (`gesture.incoming`), and the payer can throw once it has joined
the room. Either way the payer said who it's for, and nobody else can join.

Network drops: presence is tracked per participant. If a party stays away longer than the reconnect grace:
  receiver lost before CAUGHT   -> ABORTED (RECEIVER_LOST), no money moves
  thrower lost before FLICKED   -> ABORTED (THROWER_LOST)
  thrower lost after FLICKED    -> the flight continues (the signed intent exists); bounded by the flight timeout
Every function returns the events it created; the caller broadcasts them after commit.
"""
from __future__ import annotations

import time
import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, StepUpRequired, Unauthorized
from apps.events.publisher import publish
from apps.gestures.models import TERMINAL, GestureEvent, GesturePresence, GestureSession, GestureState
from apps.ledger import services as ledger
from apps.risk.services import RiskBlocked, record_block

TRANSITIONS: dict[tuple[str, str], str] = {
    (GestureState.CREATED, GestureState.LOCKED): "thrower",
    (GestureState.LOCKED, GestureState.LOCKED): "thrower",  # re-lock on a refined UWB fix
    (GestureState.LOCKED, GestureState.FLICKED): "thrower",
    (GestureState.IN_FLIGHT, GestureState.CAUGHT): "receiver",
}
LOCK_FIELDS = ("distance_m", "azimuth_deg", "elevation_deg", "source")
FLICK_FIELDS = ("velocity", "speed")
WAITING = (GestureState.CREATED, GestureState.LOCKED)
INCOMING_FOR = timedelta(minutes=2)
ABANDONED_AFTER = timedelta(minutes=10)
# Why a throw ended, when it's nobody's business but the payer's: the other phone only hears that it was stopped.
SHARED_REASONS = {"USER_ABORT", "DECLINED", "FLIGHT_TIMEOUT", "THROWER_LOST", "RECEIVER_LOST", "EXPIRED"}

Event = dict[str, Any]


class GestureError(BilyonError):
    code = "GESTURE_ERROR"


def _ms() -> int:
    return int(time.time() * 1000)


def _cfg(name: str) -> float:
    return float(settings.BILYON[name])


def gesture_intent(session_id: uuid.UUID | str, amount: int, currency: str) -> dict[str, Any]:
    return {"type": "gesture", "session_id": str(session_id), "amount": amount, "currency": currency}


def create_session(thrower: Any, kind: str, amount: int, currency: str, receiver_id: uuid.UUID) -> GestureSession:
    if kind not in GestureSession.Kind.values:
        raise BilyonError("kind must be FLICK or GRAB", code="GESTURE_BAD_KIND")
    if amount <= 0:
        raise BilyonError("Amount must be positive", code="INVALID_AMOUNT")
    if receiver_id == thrower.id:
        raise BilyonError("That's you. Pick somebody else.", code="GESTURE_SELF")
    return GestureSession.objects.create(kind=kind, thrower=thrower, receiver_id=receiver_id, amount=amount,
                                         currency=validate_currency(currency))


def offer(gs: GestureSession) -> dict[str, Any]:
    """What the person being paid sees before they say yes."""
    return {"session_id": str(gs.id), "from": gs.thrower.handle, "name": gs.thrower.display_name,
            "verified": gs.thrower.kyc_level > 0, "amount": gs.amount, "currency": gs.currency}


def incoming(user_id: uuid.UUID) -> list[dict[str, Any]]:
    """Throws waiting for this person right now: they may have opened the app only because the payer said so."""
    rows = GestureSession.objects.filter(
        receiver_id=user_id, state__in=WAITING, created_at__gte=timezone.now() - INCOMING_FOR,
        presence__user_id=F("thrower_id"), presence__connections__gt=0,
    ).select_related("thrower").order_by("-created_at")
    return [offer(gs) for gs in rows[:3]]


def seen_by(ev: Event, role: str | None) -> Event:
    """The same event for both phones, except that the payer's limits and balance stay the payer's."""
    reason = ev.get("payload", {}).get("reason")
    if role == "thrower" or reason is None or reason in SHARED_REASONS:
        return ev
    return {**ev, "payload": {"reason": "PAYER_STOPPED"}}


def role_of(gs: GestureSession, user_id: uuid.UUID) -> str | None:
    if user_id == gs.thrower_id:
        return "thrower"
    if user_id == gs.receiver_id:
        return "receiver"
    return None


def _lock(session_id: uuid.UUID) -> GestureSession:
    gs = GestureSession.objects.select_for_update().filter(id=session_id).first()
    if gs is None:
        raise GestureError("Unknown gesture session", code="GESTURE_NOT_FOUND", status_code=404)
    return gs


def _emit(gs: GestureSession, state: str, by: uuid.UUID | str | None, payload: dict[str, Any]) -> Event:
    gs.seq += 1
    gs.state = state
    ev = GestureEvent.objects.create(session=gs, seq=gs.seq, state=state, by=str(by) if by else "server",
                                     payload=payload, server_ts=_ms())
    return ev.as_message()


def _receiver_here(gs: GestureSession) -> bool:
    return GesturePresence.objects.filter(session=gs, user_id=gs.receiver_id, connections__gt=0).exists()


def snapshot(gs: GestureSession, user_id: uuid.UUID, last_seq: int | None) -> Event:
    role = role_of(gs, user_id)
    missed = [] if last_seq is None else [seen_by(e.as_message(), role) for e in gs.events.filter(seq__gt=last_seq)]
    reason = gs.abort_reason
    if reason and role != "thrower" and reason not in SHARED_REASONS:
        reason = "PAYER_STOPPED"
    return {"type": "snapshot", "session_id": str(gs.id), "kind": gs.kind, "state": gs.state, "seq": gs.seq,
            "amount": gs.amount, "currency": gs.currency, "thrower_id": str(gs.thrower_id),
            "receiver_id": str(gs.receiver_id), "role": role,
            "receiver_here": _receiver_here(gs), "reason": reason, "missed": missed}


def events_between(session_id: uuid.UUID, after: int, upto: int) -> list[Event]:
    return [e.as_message() for e in GestureEvent.objects.filter(session_id=session_id, seq__gt=after, seq__lte=upto)]


@transaction.atomic
def join(session_id: uuid.UUID, user_id: uuid.UUID, last_seq: int | None) -> tuple[Event, bool]:
    """Returns (snapshot, reconnected)."""
    gs = _lock(session_id)
    if role_of(gs, user_id) is None:
        raise GestureError("Not a participant", code="GESTURE_FORBIDDEN", status_code=403)
    presence, created = GesturePresence.objects.select_for_update().get_or_create(session=gs, user_id=user_id)
    reconnected = not created and presence.connections == 0 and presence.disconnected_at is not None
    presence.connections += 1
    presence.disconnected_at = None
    presence.save(update_fields=["connections", "disconnected_at"])
    if created and user_id == gs.thrower_id and gs.state == GestureState.CREATED:
        publish(gs.receiver_id, "gesture.incoming", offer(gs), notify=False)  # gone in seconds: not for the inbox
    return snapshot(gs, user_id, last_seq), reconnected


@transaction.atomic
def leave(session_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Returns True when the user now has no live connection to a non-terminal room (start the grace timer)."""
    gs = _lock(session_id)
    presence = GesturePresence.objects.select_for_update().filter(session=gs, user_id=user_id).first()
    if presence is None:
        return False
    presence.connections = max(0, presence.connections - 1)
    if presence.connections == 0:
        presence.disconnected_at = timezone.now()
    presence.save(update_fields=["connections", "disconnected_at"])
    return presence.connections == 0 and gs.state not in TERMINAL


def _abort(gs: GestureSession, reason: str, by: uuid.UUID | None = None) -> list[Event]:
    if gs.state in TERMINAL:
        return []
    gs.abort_reason = reason[:64]
    gs.flight_deadline = None
    ev = _emit(gs, GestureState.ABORTED, by, {"reason": reason[:64]})
    gs.save(update_fields=["state", "seq", "abort_reason", "flight_deadline", "updated_at"])
    if by != gs.receiver_id:
        publish(gs.receiver_id, "gesture.closed", {"session_id": str(gs.id)}, notify=False)
    return [ev]


def _flight_overdue(gs: GestureSession) -> bool:
    return (gs.state == GestureState.IN_FLIGHT and gs.flight_deadline is not None
            and gs.flight_deadline <= timezone.now())


def _check_step_up(gs: GestureSession, token: Any) -> None:
    """The same rule as any other payment, including both PIN and fingerprint for large ones."""
    from apps.core.stepup import require_step_up

    try:
        require_step_up(gs.thrower, gs.amount, gesture_intent(gs.id, gs.amount, gs.currency),
                        token if isinstance(token, str) else None, currency=gs.currency)
    except StepUpRequired as exc:
        raise GestureError(exc.message, code=exc.code) from exc
    except Unauthorized as exc:  # confirmed before the other person was ready, and that was minutes ago
        raise GestureError("That took a while. Confirm it once more.", code="STEP_UP_REQUIRED") from exc


@transaction.atomic
def decline(session_id: uuid.UUID, user_id: uuid.UUID) -> list[Event]:
    """"Not now" from the person it was thrown to, without joining the room."""
    gs = _lock(session_id)
    if gs.receiver_id != user_id:
        raise GestureError("Unknown gesture session", code="GESTURE_NOT_FOUND", status_code=404)
    return _abort(gs, "DECLINED", by=user_id) if gs.state in WAITING else []


@transaction.atomic
def transition(session_id: uuid.UUID, user_id: uuid.UUID, target: str, payload: dict[str, Any]
               ) -> tuple[list[Event], GestureError | None]:
    """Apply a client-requested transition. Returns (events to broadcast, error to report to the sender).

    The error is returned rather than raised when events were committed alongside it (e.g. a catch that
    arrives after the flight deadline aborts the flight)."""
    gs = _lock(session_id)
    if _flight_overdue(gs):
        return _abort(gs, "FLIGHT_TIMEOUT"), GestureError("Flight timed out", code="GESTURE_TERMINAL")
    role = role_of(gs, user_id)
    if gs.state in TERMINAL:
        raise GestureError(f"Session already {gs.state}", code="GESTURE_TERMINAL")
    if target == GestureState.ABORTED:
        if role is None:
            raise GestureError("Not a participant", code="GESTURE_FORBIDDEN")
        return _abort(gs, str(payload.get("reason", "USER_ABORT")), by=user_id), None
    allowed = TRANSITIONS.get((gs.state, target))
    if allowed is None:
        raise GestureError(f"Illegal transition {gs.state} -> {target}", code="GESTURE_ILLEGAL_TRANSITION")
    if allowed != role:
        raise GestureError(f"{target} must be sent by the {allowed}", code="GESTURE_WRONG_ROLE")

    if target == GestureState.LOCKED:
        if payload.get("source") == "named":
            if not _receiver_here(gs):
                raise GestureError("They haven't opened it yet", code="GESTURE_NO_RECEIVER")
            payload = {"source": "named"}
        else:
            dist = payload.get("distance_m")
            if not isinstance(dist, (int, float)) or isinstance(dist, bool) or dist < 0:
                raise GestureError("LOCKED needs distance_m", code="GESTURE_BAD_PAYLOAD")
        ev = _emit(gs, GestureState.LOCKED, user_id, {k: payload[k] for k in LOCK_FIELDS if k in payload})
        gs.save(update_fields=["state", "seq", "updated_at"])
        return [ev], None

    if target == GestureState.FLICKED:
        _check_step_up(gs, payload.get("step_up_token"))
        if ledger.balance_of(gs.thrower_id, gs.currency) < gs.amount:  # say so before the coin leaves
            raise GestureError("There isn't enough in your wallet", code="INSUFFICIENT_FUNDS")
        flicked = _emit(gs, GestureState.FLICKED, user_id, {k: payload[k] for k in FLICK_FIELDS if k in payload})
        timeout = _cfg("GESTURE_FLIGHT_TIMEOUT_SECONDS")
        gs.flight_deadline = timezone.now() + timedelta(seconds=timeout)
        in_flight = _emit(gs, GestureState.IN_FLIGHT, None, {"flight_deadline_ms": _ms() + int(timeout * 1000)})
        gs.save(update_fields=["state", "seq", "flight_deadline", "updated_at"])
        return [flicked, in_flight], None

    # CAUGHT. Settles in a savepoint, so a refusal (balance, limits, frozen, fraud rules) turns into a clean abort.
    try:
        with transaction.atomic():
            entry, _ = ledger.transfer(source=ledger.wallet(gs.thrower_id, gs.currency),
                                       destination=ledger.wallet(gs.receiver_id, gs.currency), amount=gs.amount,
                                       kind=f"GESTURE_{gs.kind}", idempotency_key=f"gesture:{gs.id}",
                                       metadata={"gesture_session_id": str(gs.id)},
                                       limit_payer=gs.thrower_id)
    except BilyonError as exc:
        if isinstance(exc, RiskBlocked):
            record_block(exc)  # the savepoint took the money back, the case for the fraud desk stays
        return _abort(gs, exc.code), None
    gs.settle_entry = entry
    gs.flight_deadline = None
    ev = _emit(gs, GestureState.CAUGHT, user_id, {"entry_id": str(entry.id), "amount": gs.amount,
                                                  "currency": gs.currency})
    gs.save(update_fields=["state", "seq", "settle_entry", "flight_deadline", "updated_at"])
    return [ev], None


def _apply_grace(gs: GestureSession, user_id: uuid.UUID) -> list[Event]:
    role = role_of(gs, user_id)
    if role == "receiver":
        return _abort(gs, "RECEIVER_LOST")
    if role == "thrower" and gs.state in (GestureState.CREATED, GestureState.LOCKED):
        return _abort(gs, "THROWER_LOST")
    return []  # thrower lost after FLICKED: the flight continues


@transaction.atomic
def grace_expired(session_id: uuid.UUID, user_id: uuid.UUID) -> list[Event]:
    gs = _lock(session_id)
    if gs.state in TERMINAL:
        return []
    p = GesturePresence.objects.filter(session=gs, user_id=user_id).first()
    grace = timedelta(seconds=_cfg("GESTURE_RECONNECT_GRACE_SECONDS"))
    if p is None or p.connections > 0 or p.disconnected_at is None or p.disconnected_at > timezone.now() - grace:
        return []  # reconnected (possibly on another worker) or not yet due
    return _apply_grace(gs, user_id)


@transaction.atomic
def flight_expired(session_id: uuid.UUID) -> list[Event]:
    gs = _lock(session_id)
    return _abort(gs, "FLIGHT_TIMEOUT") if _flight_overdue(gs) else []


@transaction.atomic
def _expire(session_id: uuid.UUID) -> list[Event]:
    gs = _lock(session_id)
    return _abort(gs, "EXPIRED") if gs.state in WAITING else []


def sweep_stale() -> list[tuple[uuid.UUID, list[Event]]]:
    """Safety net for timers lost with a crashed worker, and the end of throws nobody finished (`manage.py bilyon_sweep`)."""
    out: list[tuple[uuid.UUID, list[Event]]] = []
    for sid in GestureSession.objects.filter(state__in=WAITING, created_at__lte=timezone.now() - ABANDONED_AFTER
                                             ).values_list("id", flat=True):
        if evs := _expire(sid):
            out.append((sid, evs))
    for sid in GestureSession.objects.filter(state=GestureState.IN_FLIGHT, flight_deadline__lte=timezone.now()
                                             ).values_list("id", flat=True):
        if evs := flight_expired(sid):
            out.append((sid, evs))
    cutoff = timezone.now() - timedelta(seconds=_cfg("GESTURE_RECONNECT_GRACE_SECONDS"))
    for p in GesturePresence.objects.filter(connections=0, disconnected_at__lte=cutoff).exclude(
            session__state__in=TERMINAL).values("session_id", "user_id"):
        if evs := grace_expired(p["session_id"], p["user_id"]):
            out.append((p["session_id"], evs))
    return out
