"""Fresh confirmation for one exact action.

The server describes the action as an `intent` (who, how much, which device...). The client confirms that intent with
the PIN, with this phone's fingerprint/face key, or with a passkey, and gets a short-lived grant bound to its hash. A
grant works for one request only (retries of the *same* request, i.e. the same Idempotency-Key, are fine).

  up to STEP_UP_THRESHOLD       nothing extra, unless the user asked to confirm every payment (the default)
  above it                      any one method
  above STEP_UP_STRONG          fingerprint/face AND PIN, once the user has turned fingerprint/face on
  started by somebody else      always confirmed: money requests, checkouts, split bills, mini-apps
"""
from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.core.cache import cache

from apps.core.crypto import tokens
from apps.core.errors import StepUpRequired
from apps.core.middleware import idempotency_key_var

BIOMETRIC = {"bio", "passkey"}


def _home(amount: int, currency: str | None) -> int:
    from apps.fx.home import to_home

    return to_home(amount, currency)


def _has_bio(user: Any) -> bool:
    from apps.accounts.models import TrustedDevice

    return TrustedDevice.objects.filter(user_id=user.id, revoked_at__isnull=True,
                                        bio_public_key__isnull=False).exists()


def methods_for(user: Any) -> list[str]:
    from apps.accounts.models import WebAuthnCredential

    out = ["pin"] if getattr(user, "pin_hash", "") else []
    if _has_bio(user):
        out.append("bio")
    if WebAuthnCredential.objects.filter(user_id=user.id).exists() or not out:
        out.append("passkey")
    return out


def needs_step_up(user: Any, amount: int, currency: str | None) -> bool:
    return (_home(amount, currency) > settings.BILYON["STEP_UP_THRESHOLD_MINOR"]
            or bool(getattr(user, "always_confirm", False)))


def confirmation(user: Any, amount: int, intent: dict[str, Any], currency: str | None = None) -> dict[str, Any]:
    """What to confirm and with what: the `detail` of a STEP_UP_REQUIRED answer."""
    methods = methods_for(user)
    both = _home(amount, currency) > settings.BILYON["STEP_UP_STRONG_MINOR"] and "pin" in methods and "bio" in methods
    return {"intent": intent, "intent_hash": tokens.intent_hash(intent), "methods": methods,
            "need": "all" if both else "any"}


def require_step_up(user: Any, amount: int, intent: dict[str, Any], token: str | None, *, force: bool = False,
                    currency: str | None = None) -> None:
    """Raise unless the action is small enough or freshly confirmed. `force` asks whatever the amount (new keys,
    offline money, security settings). On failure the 401 carries `detail.intent`; the client confirms it and
    retries."""
    ccy = currency or intent.get("currency")
    if not force and not needs_step_up(user, amount, ccy):
        return
    detail = confirmation(user, amount, intent, ccy)
    both, expected = detail["need"] == "all", detail["intent_hash"]
    if not token:
        raise StepUpRequired("Confirm this with your fingerprint or face, then your PIN" if both
                             else "Confirm this with your PIN or biometrics", detail=detail)
    check_grant(user.id, expected, token, detail, both=both)


def check_grant(user_id: Any, expected_hash: str, token: str, detail: dict[str, Any] | None = None, *,
                both: bool = False) -> dict[str, Any]:
    detail = detail or {}
    claims = tokens.decode(token, typ="step_up")
    if claims["sub"] != str(user_id) or claims["ih"] != expected_hash:
        raise StepUpRequired("This confirmation was for a different action", code="STEP_UP_MISMATCH", detail=detail)
    amr = set(claims.get("amr", []))
    if both and not ("pin" in amr and amr & BIOMETRIC):
        raise StepUpRequired("This amount needs your fingerprint or face and your PIN", detail=detail)
    use = idempotency_key_var.get() or uuid.uuid4().hex
    key = f"stepup:{claims.get('jti', '')}"
    if not cache.add(key, use, timeout=settings.BILYON["STEP_UP_TTL_SECONDS"] + 60) and cache.get(key) != use:
        raise StepUpRequired("This confirmation was already used", code="STEP_UP_USED", detail=detail)
    return claims
