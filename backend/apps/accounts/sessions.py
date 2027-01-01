"""Revocable sessions. Every session token carries `sid`, the id of an AuthSession row; signing out, removing a
device, resetting a PIN or "sign out everywhere" revokes rows, and a revoked token stops working immediately."""
from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import AuthSession, TrustedDevice, User
from apps.accounts.security import client_ip
from apps.core.crypto import tokens
from apps.core.errors import Unauthorized

TOUCH_EVERY = timedelta(seconds=60)


def start(user: User, request: Any, method: str, device: TrustedDevice | None = None) -> str:
    cfg = settings.BILYON
    # A session the phone signs every request of may live longer than a plain bearer one (browser, passkey).
    ttl = cfg["SESSION_TTL_SECONDS"] if device and device.public_key else cfg["SESSION_TTL_UNBOUND_SECONDS"]
    meta = getattr(request, "META", {}) if request is not None else {}
    s = AuthSession.objects.create(user=user, device=device, method=method, ip=client_ip(request),
                                   user_agent=meta.get("HTTP_USER_AGENT", "")[:200],
                                   expires_at=timezone.now() + timedelta(seconds=ttl), last_seen_at=timezone.now())
    return tokens.issue_session(str(user.id), str(s.id), ttl)


def touch(sid: uuid.UUID, user_id: uuid.UUID) -> AuthSession:
    s = AuthSession.objects.select_related("user", "device").filter(id=sid, user_id=user_id).first()
    now = timezone.now()
    if s is None or s.revoked_at is not None:
        raise Unauthorized("Session has been signed out", code="SESSION_REVOKED")
    if s.expires_at <= now:
        raise Unauthorized("Session expired", code="TOKEN_EXPIRED")
    if s.last_seen_at is None or now - s.last_seen_at > TOUCH_EVERY:
        AuthSession.objects.filter(id=s.id).update(last_seen_at=now)
    return s


def current(request: Any) -> AuthSession | None:
    """The session this request is signed in with (set by the authentication class)."""
    return getattr(getattr(request, "_request", request), "bilyon_session", None)


def current_sid(request: Any) -> uuid.UUID | None:
    token = getattr(request, "auth", None)
    if not isinstance(token, str):
        return None
    try:
        return uuid.UUID(str(tokens.decode(token, typ="session").get("sid")))
    except Exception:  # noqa: BLE001
        return None


def revoke(user_id: uuid.UUID, *, sid: uuid.UUID | None = None, device: TrustedDevice | None = None,
           all_except: uuid.UUID | None = None, everything: bool = False) -> int:
    q = AuthSession.objects.filter(user_id=user_id, revoked_at__isnull=True)
    if sid is not None:
        q = q.filter(id=sid)
    elif device is not None:
        q = q.filter(device=device)
    elif all_except is not None:
        q = q.exclude(id=all_except)
    elif not everything:
        return 0
    if everything or all_except is not None:  # browser sessions too
        User.objects.filter(id=user_id).update(web_epoch=F("web_epoch") + 1)
    return q.update(revoked_at=timezone.now())


def out(s: AuthSession, current: uuid.UUID | None) -> dict[str, Any]:
    return {"id": str(s.id), "method": s.method, "ip": s.ip, "user_agent": s.user_agent,
            "device": {"id": str(s.device.id), "name": s.device.name, "platform": s.device.platform}
            if s.device else None,
            "created_at": s.created_at.isoformat(),
            "last_seen_at": s.last_seen_at.isoformat() if s.last_seen_at else None,
            "current": s.id == current}
