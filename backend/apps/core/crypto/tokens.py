"""Compact HS256 JWTs for sessions and step-up grants (RFC 7519 subset). Each token type is signed with its own key
(see keys.py), so a session token can never be replayed as a step-up grant or the other way round."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from typing import Any

from django.conf import settings

from apps.core.crypto import keys
from apps.core.errors import Unauthorized


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def encode(claims: dict[str, Any]) -> str:
    header = b64u(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = b64u(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    return f"{header}.{body}.{b64u(keys.mac('token/' + str(claims['typ']), f'{header}.{body}'.encode()))}"


def decode(token: str, *, typ: str) -> dict[str, Any]:
    try:
        header_b64, body_b64, sig_b64 = token.split(".")
        if json.loads(b64u_decode(header_b64)).get("alg") != "HS256":
            raise ValueError("alg")
        if not keys.mac_ok("token/" + typ, f"{header_b64}.{body_b64}".encode(), b64u_decode(sig_b64)):
            raise ValueError("sig")
        claims = json.loads(b64u_decode(body_b64))
    except Exception as exc:  # noqa: BLE001 - any parse failure is an auth failure
        raise Unauthorized("Invalid token") from exc
    if claims.get("typ") != typ:
        raise Unauthorized("Wrong token type")
    if int(claims.get("exp", 0)) < int(time.time()):
        raise Unauthorized("Token expired", code="TOKEN_EXPIRED")
    return claims


def issue_session(user_id: str, session_id: str, ttl: int | None = None) -> str:
    """`sid` names a server-side AuthSession row, so the token can be revoked before it expires."""
    now = int(time.time())
    return encode({"sub": user_id, "sid": session_id, "typ": "session", "iat": now,
                   "exp": now + (ttl or settings.BILYON["SESSION_TTL_SECONDS"]), "jti": secrets.token_urlsafe(12)})


def issue(typ: str, claims: dict[str, Any], ttl: int) -> str:
    """Short-lived purpose tokens (e.g. the SMS-verified enrolment ticket)."""
    now = int(time.time())
    return encode({**claims, "typ": typ, "iat": now, "exp": now + ttl})


def issue_step_up(user_id: str, intent_hash_hex: str, amr: list[str]) -> str:
    """`amr` says how the person confirmed: "pin", "bio" (this phone's fingerprint/face key) or "passkey".
    `jti` makes the grant single use (see apps.core.stepup)."""
    now = int(time.time())
    return encode({"sub": user_id, "typ": "step_up", "ih": intent_hash_hex, "amr": sorted(set(amr)), "iat": now,
                   "exp": now + settings.BILYON["STEP_UP_TTL_SECONDS"], "jti": secrets.token_urlsafe(12)})


def intent_hash(intent: dict[str, Any]) -> str:
    """Canonical SHA-256 of a payment intent; binds a biometric assertion to exactly one payment."""
    return hashlib.sha256(json.dumps(intent, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
