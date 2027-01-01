from __future__ import annotations

import hashlib
import secrets
import uuid
from typing import Any

from django.core.cache import cache
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.request import Request

from apps.core.crypto import tokens
from apps.core.errors import Unauthorized


def session_from_token(token: str) -> Any:
    """Valid signature + unexpired + the server-side session still exists and is not revoked."""
    from apps.accounts.sessions import touch

    claims = tokens.decode(token, typ="session")
    try:
        sid = uuid.UUID(str(claims.get("sid")))
        uid = uuid.UUID(claims["sub"])
    except (KeyError, ValueError) as exc:
        raise Unauthorized("Invalid session") from exc
    session = touch(sid, uid)
    if not session.user.is_active:
        raise Unauthorized("Account is not active", code="ACCOUNT_LOCKED")
    return session


TICKET_TTL = 30


def issue_socket_ticket(session: Any) -> str:
    """WebSockets can't carry an Authorization header from a phone, and a session token in a URL ends up in access
    logs. So the app trades its (signed) session for a random ticket that opens one socket within 30 seconds."""
    ticket = secrets.token_urlsafe(24)
    cache.set("ws:" + hashlib.sha256(ticket.encode()).hexdigest(), str(session.id), timeout=TICKET_TTL)
    return ticket


def user_from_socket_ticket(ticket: str) -> Any:
    from apps.accounts.models import AuthSession
    from apps.accounts.sessions import touch

    key = "ws:" + hashlib.sha256((ticket or "").encode()).hexdigest()
    sid = cache.get(key)
    # delete() reports whether the key was still there, so two sockets can't share one ticket
    if not sid or not cache.delete(key):
        raise Unauthorized("Connect again", code="TICKET_INVALID")
    s = AuthSession.objects.filter(id=sid).first()
    if s is None:
        raise Unauthorized("Session has been signed out", code="SESSION_REVOKED")
    user = touch(s.id, s.user_id).user
    if not user.is_active:
        raise Unauthorized("Account is not active", code="ACCOUNT_LOCKED")
    return user


class BearerSessionAuthentication(BaseAuthentication):
    """`Authorization: Bearer <session JWT>`. Sessions started on a phone also need that phone's signature on every
    request (`Bilyon-Proof`, see apps.accounts.deviceproof)."""

    keyword = b"bearer"

    def authenticate(self, request: Request) -> tuple[Any, str] | None:
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != self.keyword:
            return None
        if len(parts) != 2:
            raise AuthenticationFailed("Malformed Authorization header")
        token = parts[1].decode()
        try:
            session = session_from_token(token)
            if (key := session.device_key) is not None:
                from apps.accounts import deviceproof

                deviceproof.verify(request, key, token)
        except Unauthorized as exc:
            err = AuthenticationFailed(exc.message)
            err.bilyon_code = exc.code  # type: ignore[attr-defined]
            err.bilyon_detail = exc.detail  # type: ignore[attr-defined]
            raise err from exc
        request._request.bilyon_session = session
        return session.user, token

    def authenticate_header(self, request: Request) -> str:
        return 'Bearer realm="bilyon"'
