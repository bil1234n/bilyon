from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class TimeStampedModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        abstract = True


class IdempotencyRecord(models.Model):
    """Stored response for an (user, scope, Idempotency-Key). Same key + same body replays; different body is 409."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    scope = models.CharField(max_length=32)
    key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    status_code = models.PositiveSmallIntegerField()
    response = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "idempotency_records"
        constraints = [models.UniqueConstraint(fields=["user", "scope", "key"], name="uq_idempotency_user_scope_key")]

    def __str__(self) -> str:
        return f"{self.scope}:{self.key}"


class SharedValue(models.Model):
    """What all copies of the server must agree on, when there is no Redis: spent codes, rate limits, and the few live
    messages too long for a notification. Written by apps/core/pgshared.py, never through this model."""

    key = models.CharField(max_length=250, primary_key=True)
    value = models.JSONField()
    expires_at = models.DateTimeField(null=True, db_index=True)

    class Meta:
        db_table = "shared_values"

    def __str__(self) -> str:
        return self.key
