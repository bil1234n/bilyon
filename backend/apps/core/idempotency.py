"""Idempotent execution of money-moving requests.

Layer 1: IdempotencyRecord(user, scope, key) stores the request hash and response.
Layer 2: journal entries carry a UNIQUE idempotency key derived from the client key, so two concurrent
         duplicates race on the database constraint; the loser rolls back and replays the winner.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

from django.db import IntegrityError, transaction
from rest_framework.request import Request

from apps.core.errors import BilyonError, Conflict
from apps.core.models import IdempotencyRecord


def idempotency_key(request: Request) -> str:
    key = request.headers.get("Idempotency-Key", "")
    if not 8 <= len(key) <= 100:
        raise BilyonError("Idempotency-Key header (8-100 chars) is required", code="IDEMPOTENCY_KEY_REQUIRED")
    return key


def _hash(body: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def run_idempotent(user: Any, scope: str, key: str, body: dict[str, Any],
                   fn: Callable[[], dict[str, Any]], status_code: int = 200,
                   redact: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> tuple[int, dict[str, Any]]:
    """`redact` strips one-time secrets from the *stored* copy; the first response still carries them."""
    req_hash = _hash(body)

    def replay(rec: IdempotencyRecord) -> tuple[int, dict[str, Any]]:
        if rec.request_hash != req_hash:
            raise Conflict("Idempotency-Key reused with a different request", code="IDEMPOTENCY_KEY_REUSED")
        return rec.status_code, {**rec.response, "idempotent_replay": True}

    existing = IdempotencyRecord.objects.filter(user=user, scope=scope, key=key).first()
    if existing:
        return replay(existing)
    try:
        with transaction.atomic():
            response = fn()
            IdempotencyRecord.objects.create(user=user, scope=scope, key=key, request_hash=req_hash,
                                             status_code=status_code,
                                             response=redact(response) if redact else response)
        return status_code, response
    except IntegrityError:
        rec = IdempotencyRecord.objects.filter(user=user, scope=scope, key=key).first()
        if rec:
            return replay(rec)
        raise
