"""Authenticator-app codes (RFC 6238: SHA-1, 6 digits, 30 s) for the web dashboard and the staff console, with
one-time backup codes. The shared secret is encrypted at rest; a code can't be used twice."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import Any
from urllib.parse import quote

from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone

from apps.accounts import security
from apps.accounts.models import User
from apps.core import throttle
from apps.core.crypto import vault
from apps.core.errors import BilyonError, Unauthorized

STEP = 30


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret_b32: str, step: int) -> str:
    digest = hmac.new(base64.b32decode(secret_b32), struct.pack(">Q", step), hashlib.sha1).digest()  # noqa: S324
    o = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[o:o + 4])[0] & 0x7FFFFFFF) % 10**6:06d}"


def match_step(secret_b32: str, code: str, after: int, now: float | None = None) -> int | None:
    """The time step this code belongs to (one step of drift each way), only if it is newer than `after`."""
    current = int((now or time.time()) // STEP)
    for step in (current, current - 1, current + 1):
        if step > after and hmac.compare_digest(code_at(secret_b32, step), code):
            return step
    return None


def uri(user: User, secret_b32: str) -> str:
    label = quote(f"Bilyon:{user.phone or user.handle}")
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer=Bilyon&digits=6&period={STEP}"


def _context(user: User) -> str:
    return f"totp:{user.id}"


def enable(user: User, secret_b32: str, code: str, request: Any) -> list[str]:
    """Turn it on once the app shows the right code. Returns ten backup codes, shown once."""
    step = match_step(secret_b32, (code or "").strip(), 0)
    if step is None:
        raise BilyonError("That code isn't right. Check your phone's clock and try again.", code="TOTP_WRONG")
    backup = [f"{secrets.randbelow(10**4):04d}-{secrets.randbelow(10**4):04d}" for _ in range(10)]
    user.totp_secret = vault.seal_text(secret_b32, _context(user))
    user.totp_enabled_at, user.totp_last_step = timezone.now(), step
    user.totp_backup_hashes = [make_password(c.replace("-", "")) for c in backup]
    user.save(update_fields=["totp_secret", "totp_enabled_at", "totp_last_step", "totp_backup_hashes"])
    security.record(user, "TWO_FACTOR_ON", request)
    return backup


def disable(user: User, code: str, request: Any) -> None:
    check(user.id, code)
    User.objects.filter(id=user.id).update(totp_secret="", totp_enabled_at=None, totp_last_step=0,
                                           totp_backup_hashes=[])
    security.record(user, "TWO_FACTOR_OFF", request)


def check(user_id: Any, code: str) -> None:
    """Accepts a current app code or an unused backup code; either works once."""
    throttle.hit(f"totp:{user_id}", 10, 900, "Too many wrong codes. Try again in 15 minutes.", "TOTP_LOCKED")
    clean = (code or "").replace(" ", "").replace("-", "")
    with transaction.atomic():
        u = User.objects.select_for_update().get(id=user_id)
        if not u.totp_enabled_at:
            raise BilyonError("Two-step sign-in is off", code="TOTP_OFF")
        if len(clean) == 6:
            step = match_step(vault.open_text(u.totp_secret, _context(u)), clean, u.totp_last_step)
            if step is not None:
                User.objects.filter(id=u.id).update(totp_last_step=step)
                return
        elif len(clean) == 8:
            for h in u.totp_backup_hashes:
                if check_password(clean, h):
                    User.objects.filter(id=u.id).update(
                        totp_backup_hashes=[x for x in u.totp_backup_hashes if x != h])
                    return
    raise Unauthorized("Wrong code", code="TOTP_WRONG")
