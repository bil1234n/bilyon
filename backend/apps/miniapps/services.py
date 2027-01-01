"""Mini-App platform: embedded third-party apps request payments through signed intents.

The mini-app's backend signs canonical_json({app_id, external_ref, amount, currency, memo, expires_at}) with its
registered P-256 key (ES256, raw r||s, base64url). The wallet displays the server's copy of the intent, the user
approves with biometrics, and funds move to the app owner exactly once per (app_id, external_ref).
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u_decode
from apps.core.currency import validate_currency
from apps.core.errors import BilyonError, Conflict, Forbidden, Gone, NotFound
from apps.ledger import services as ledger
from apps.miniapps.models import MiniApp, MiniAppIntent

ALLOWED_SCOPES = {"profile.handle", "payments.request"}


def canonical_intent(fields: dict[str, Any]) -> bytes:
    return json.dumps(fields, separators=(",", ":"), sort_keys=True).encode()


def register_app(owner: Any, name: str, public_key: bytes, scopes: list[str]) -> MiniApp:
    cose.load_public_key(public_key)
    bad = set(scopes) - ALLOWED_SCOPES
    if bad:
        raise BilyonError(f"Unknown scopes {sorted(bad)}", code="MINIAPP_BAD_SCOPE")
    return MiniApp.objects.create(owner=owner, name=name[:80], public_key=public_key, scopes=sorted(set(scopes)))


def create_intent(app_id: uuid.UUID, *, external_ref: str, amount: int, currency: str, memo: str, expires_at: int,
                  signature: str) -> MiniAppIntent:
    app = MiniApp.objects.filter(id=app_id, is_active=True).first()
    if app is None:
        raise NotFound("Mini-app not found", code="MINIAPP_NOT_FOUND")
    if "payments.request" not in app.scopes:
        raise Forbidden("Mini-app lacks payments.request scope", code="MINIAPP_SCOPE")
    currency = validate_currency(currency)
    exp = datetime.fromtimestamp(expires_at, UTC)
    if exp <= timezone.now():
        raise Gone("Intent already expired", code="MINIAPP_INTENT_EXPIRED")
    msg = canonical_intent({"app_id": str(app_id), "external_ref": external_ref, "amount": amount,
                            "currency": currency, "memo": memo, "expires_at": expires_at})
    try:
        cose.load_public_key(bytes(app.public_key)).verify(cose.raw_to_der(b64u_decode(signature)), msg,
                                                           ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, cose.CoseError, ValueError) as exc:
        raise Forbidden("Bad mini-app signature", code="MINIAPP_BAD_SIGNATURE") from exc
    try:
        with transaction.atomic():
            intent, created = MiniAppIntent.objects.get_or_create(
                app=app, external_ref=external_ref,
                defaults={"amount": amount, "currency": currency, "memo": memo[:140], "expires_at": exp})
    except IntegrityError:
        intent, created = MiniAppIntent.objects.get(app=app, external_ref=external_ref), False
    if not created and (intent.amount, intent.currency) != (amount, currency):
        raise Conflict("external_ref reused with different terms", code="MINIAPP_REF_CONFLICT")
    return intent


def expire_if_due(intent_id: uuid.UUID) -> None:
    MiniAppIntent.objects.filter(id=intent_id, status=MiniAppIntent.Status.PENDING,
                                 expires_at__lte=timezone.now()).update(status=MiniAppIntent.Status.EXPIRED)


def approve_intent(user: Any, intent_id: uuid.UUID) -> MiniAppIntent:
    expire_if_due(intent_id)
    with transaction.atomic():
        intent = MiniAppIntent.objects.select_for_update().select_related("app").filter(id=intent_id).first()
        if intent is None:
            raise NotFound("Intent not found", code="MINIAPP_INTENT_NOT_FOUND")
        if intent.status == MiniAppIntent.Status.APPROVED:
            if intent.payer_id != user.id:
                raise Conflict("Intent already paid", code="MINIAPP_INTENT_PAID")
            return intent
        if intent.status == MiniAppIntent.Status.EXPIRED:
            raise Gone("Intent expired", code="MINIAPP_INTENT_EXPIRED")
        if intent.app.owner_id == user.id:
            raise BilyonError("This shop is yours, so you can't buy from it.", code="MINIAPP_SELF")
        entry, _ = ledger.transfer(source=ledger.wallet(user.id, intent.currency),
                                   destination=ledger.wallet(intent.app.owner_id, intent.currency),
                                   amount=intent.amount, kind="MINIAPP_PAYMENT", idempotency_key=f"miniapp:{intent.id}",
                                   metadata={"app_id": str(intent.app_id), "app_name": intent.app.name, "memo": intent.memo,
                                             "external_ref": intent.external_ref},
                                   limit_payer=user.id)
        intent.status, intent.payer, intent.entry = MiniAppIntent.Status.APPROVED, user, entry
        intent.save(update_fields=["status", "payer", "entry"])
    return intent
