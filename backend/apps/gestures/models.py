from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class GestureState(models.TextChoices):
    CREATED = "CREATED"
    LOCKED = "LOCKED"
    FLICKED = "FLICKED"
    IN_FLIGHT = "IN_FLIGHT"
    CAUGHT = "CAUGHT"
    ABORTED = "ABORTED"


TERMINAL = {GestureState.CAUGHT, GestureState.ABORTED}


class GestureSession(models.Model):
    """Server-authoritative state of one Flick / Grab. All mutation happens under SELECT ... FOR UPDATE, so any
    number of ASGI workers can serve the two phones; fan-out goes through the Channels layer (Redis in prod)."""

    class Kind(models.TextChoices):
        FLICK = "FLICK"
        GRAB = "GRAB"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    thrower = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    receiver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="+")
    amount = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    state = models.CharField(max_length=12, choices=GestureState.choices, default=GestureState.CREATED)
    seq = models.PositiveIntegerField(default=0)
    flight_deadline = models.DateTimeField(null=True, blank=True)
    settle_entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    abort_reason = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "gesture_sessions"
        indexes = [models.Index(fields=["state", "flight_deadline"])]

    def __str__(self) -> str:
        return f"{self.kind} {self.amount} {self.currency} [{self.state}]"


class GestureEvent(models.Model):
    """Durable, numbered event log: reconnecting clients replay everything after their last seq."""

    id = models.BigAutoField(primary_key=True)
    session = models.ForeignKey(GestureSession, on_delete=models.CASCADE, related_name="events")
    seq = models.PositiveIntegerField()
    state = models.CharField(max_length=12, choices=GestureState.choices)
    by = models.CharField(max_length=36)  # user id or "server"
    payload = models.JSONField(default=dict)
    server_ts = models.BigIntegerField()

    class Meta:
        db_table = "gesture_events"
        constraints = [models.UniqueConstraint(fields=["session", "seq"], name="uq_gesture_event_seq")]
        ordering = ["seq"]

    def __str__(self) -> str:
        return f"#{self.seq} {self.state}"

    def as_message(self) -> dict[str, object]:
        return {"type": "state", "state": self.state, "seq": self.seq, "by": self.by, "payload": self.payload,
                "server_ts": self.server_ts}


class GesturePresence(models.Model):
    session = models.ForeignKey(GestureSession, on_delete=models.CASCADE, related_name="presence")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    connections = models.PositiveIntegerField(default=0)
    disconnected_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "gesture_presence"
        constraints = [models.UniqueConstraint(fields=["session", "user"], name="uq_gesture_presence")]

    def __str__(self) -> str:
        return f"{self.user_id} x{self.connections}"
