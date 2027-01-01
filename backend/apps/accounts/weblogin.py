"""Sign in to the web dashboard by scanning a QR code with the app.

The browser gets a random value it keeps in its session cookie, a QR code with the login's id, and a two-digit number.
The phone scans the code, sees which browser and where, picks the matching number out of three and confirms with
PIN or biometrics; the request itself is signed by the phone's key. A photo of someone else's QR code (the classic
trick against this kind of login) fails on the number, and the phone shows a place and browser that isn't yours.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.accounts import security
from apps.accounts.models import User, WebLogin
from apps.core.errors import BilyonError, NotFound

TTL = 180


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def begin(request: Any) -> tuple[WebLogin, str]:
    secret = secrets.token_urlsafe(32)
    meta = getattr(request, "META", {})
    row = WebLogin.objects.create(browser_hash=_hash(secret), number=10 + secrets.randbelow(90),
                                  ip=security.client_ip(request), user_agent=meta.get("HTTP_USER_AGENT", "")[:200],
                                  expires_at=timezone.now() + timedelta(seconds=TTL))
    return row, secret


def _pending(login_id: uuid.UUID, lock: bool = False) -> WebLogin:
    q = WebLogin.objects.select_for_update() if lock else WebLogin.objects
    row = q.filter(id=login_id).first()
    if row is None or row.status != WebLogin.Status.PENDING or row.expires_at <= timezone.now():
        raise NotFound("This sign-in has expired. Refresh the page on your computer.", code="WEB_LOGIN_EXPIRED")
    return row


def browser_name(ua: str) -> str:
    browser = next((n for key, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                     ("Chrome/", "Chrome"), ("Safari/", "Safari")) if key in ua), "A browser")
    system = next((n for key, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"),
                                    ("Mac OS", "Mac"), ("Linux", "Linux")) if key in ua), "")
    return f"{browser} on {system}" if system else browser


def describe(login_id: uuid.UUID) -> dict[str, Any]:
    row = _pending(login_id)
    choices = {row.number}
    while len(choices) < 3:
        choices.add(10 + secrets.randbelow(90))
    order = list(choices)
    secrets.SystemRandom().shuffle(order)
    return {"id": str(row.id), "browser": browser_name(row.user_agent), "ip": row.ip, "numbers": order,
            "created_at": row.created_at.isoformat()}


def answer(user: User, login_id: uuid.UUID, number: int | None, approve: bool, request: Any) -> None:
    with transaction.atomic():
        row = _pending(login_id, lock=True)
        if not approve:
            WebLogin.objects.filter(id=row.id).update(status=WebLogin.Status.DENIED)
            return
        ok = number == row.number
        if ok:
            WebLogin.objects.filter(id=row.id).update(status=WebLogin.Status.APPROVED, user=user)
            security.record(user, "WEB_LOGIN_APPROVED", request, browser=browser_name(row.user_agent))
        else:  # one guess: a wrong number means this isn't the screen in front of you
            WebLogin.objects.filter(id=row.id).update(status=WebLogin.Status.DENIED, attempts=1)
    if not ok:
        raise BilyonError("That isn't the number on the screen, so the sign-in was cancelled.",
                          code="WEB_LOGIN_MISMATCH")


def poll(login_id: uuid.UUID, browser_secret: str) -> tuple[str, User | None]:
    """Called by the browser. The approved login is handed over once, only to the browser that started it."""
    with transaction.atomic():
        row = WebLogin.objects.select_for_update(of=("self",)).select_related("user").filter(
            id=login_id, browser_hash=_hash(browser_secret or "")).first()
        if row is None:
            return "EXPIRED", None
        if row.status == WebLogin.Status.PENDING and row.expires_at <= timezone.now():
            return "EXPIRED", None
        if row.status != WebLogin.Status.APPROVED:
            return row.status, None
        WebLogin.objects.filter(id=row.id).update(status=WebLogin.Status.USED)
        return "APPROVED", row.user if row.user and row.user.is_active else None
