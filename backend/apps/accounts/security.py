from __future__ import annotations

import ipaddress
from typing import Any

from django.conf import settings

from apps.accounts.models import SecurityEvent


def client_ip(request: Any) -> str | None:
    """The caller's address. X-Forwarded-For is only believed as far as our own proxies wrote it: with
    TRUSTED_PROXY_COUNT = 1 the last entry was added by our load balancer, and anything before it is whatever the
    caller typed. With 0 (no proxy) the header is ignored."""
    if request is None:
        return None
    meta = getattr(request, "META", {})
    hops = int(settings.BILYON["TRUSTED_PROXY_COUNT"])
    chain = [p.strip() for p in meta.get("HTTP_X_FORWARDED_FOR", "").split(",") if p.strip()]
    candidate = chain[-hops] if 0 < hops <= len(chain) else meta.get("REMOTE_ADDR")
    try:
        return str(ipaddress.ip_address((candidate or "").strip()))
    except ValueError:
        return None


def record(user: Any, kind: str, request: Any = None, **detail: Any) -> SecurityEvent:
    from apps.events.publisher import publish

    ev = SecurityEvent.objects.create(
        user=user, kind=kind, ip=client_ip(request),
        user_agent=(getattr(request, "META", {}).get("HTTP_USER_AGENT", "") if request else "")[:200], detail=detail)
    publish(user.id, "security.event", {"kind": kind})
    return ev


def out(ev: SecurityEvent) -> dict[str, Any]:
    return {"id": ev.id, "kind": ev.kind, "ip": ev.ip, "user_agent": ev.user_agent, "detail": ev.detail,
            "created_at": ev.created_at.isoformat()}
