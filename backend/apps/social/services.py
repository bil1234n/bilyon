"""@handle directory: Bilyon handles and verified external social handles -> public keys.

Linking an external handle issues a challenge the user publishes on that platform. Verification fetches the
proof URL, which must be https, on the platform's own domain and under the claimed handle, and requires the
exact challenge in the page body. Verified handles cannot be claimed by another account.
"""
from __future__ import annotations

import re
import secrets
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services import normalize_handle
from apps.core import nethttp
from apps.core.crypto.tokens import b64u
from apps.core.errors import BilyonError, Conflict, NotFound
from apps.offline.models import Device
from apps.social.models import SocialLink

PLATFORM_DOMAINS: dict[str, tuple[str, ...]] = {
    "x": ("x.com", "twitter.com"),
    "instagram": ("instagram.com",),
    "tiktok": ("tiktok.com",),
    "github": ("github.com", "gist.github.com"),
    "telegram": ("t.me",),
}
_PLATFORM_HANDLE = re.compile(r"[a-z0-9_.\-]{1,64}")

Fetcher = Callable[[str], str]


def http_fetch(url: str) -> str:
    code, body = nethttp.fetch("GET", url, timeout=5.0, headers={"User-Agent": "BilyonVerifier/1.0"})
    if code != 200:
        raise BilyonError(f"The page answered {code}", code="PROFILE_UNREACHABLE")
    return body.decode(errors="replace")


_fetcher: Fetcher = http_fetch


def set_fetcher(f: Fetcher | None) -> None:
    """Testing / alternate-transport hook."""
    global _fetcher
    _fetcher = f or http_fetch


def normalize_platform_handle(platform: str, handle: str) -> tuple[str, str]:
    platform = platform.lower()
    if platform not in PLATFORM_DOMAINS:
        raise BilyonError(f"Unsupported platform {platform}", code="UNSUPPORTED_PLATFORM")
    h = handle.strip().lstrip("@").lower()
    if not _PLATFORM_HANDLE.fullmatch(h):
        raise BilyonError("Invalid platform handle", code="INVALID_HANDLE")
    return platform, h


def _challenge() -> str:
    return f"bilyon-verify:{secrets.token_urlsafe(12)}"


@transaction.atomic
def start_link(user: User, platform: str, handle: str) -> SocialLink:
    platform, handle = normalize_platform_handle(platform, handle)
    existing = SocialLink.objects.select_for_update().filter(platform=platform, platform_handle=handle).first()
    if existing and existing.user_id != user.id:
        if existing.verified_at is not None:
            raise Conflict("Handle is already verified by another account", code="SOCIAL_HANDLE_TAKEN")
        existing.delete()  # unverified claims go to whoever proves ownership
        existing = None
    if existing:
        existing.challenge, existing.verified_at = _challenge(), None
        existing.save(update_fields=["challenge", "verified_at"])
        return existing
    return SocialLink.objects.create(user=user, platform=platform, platform_handle=handle, challenge=_challenge())


def verify_link(user: User, platform: str, handle: str, proof_url: str) -> SocialLink:
    platform, handle = normalize_platform_handle(platform, handle)
    link = SocialLink.objects.filter(platform=platform, platform_handle=handle, user=user).first()
    if link is None:
        raise NotFound("Start the link first", code="SOCIAL_LINK_NOT_FOUND")
    u = urlparse(proof_url)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not any(host == d or host.endswith("." + d) for d in PLATFORM_DOMAINS[platform]):
        raise BilyonError("Proof URL must be an https URL on the platform's domain", code="SOCIAL_BAD_PROOF_URL")
    if handle not in (u.path or "").lower():
        raise BilyonError("Proof URL must belong to the claimed handle", code="SOCIAL_BAD_PROOF_URL")
    try:
        body = _fetcher(proof_url)
    except Exception as exc:  # noqa: BLE001
        raise BilyonError("Could not fetch proof", code="SOCIAL_PROOF_UNREACHABLE") from exc
    if link.challenge not in body:
        raise BilyonError("Challenge not found at proof URL", code="SOCIAL_PROOF_MISSING")
    link.proof_url, link.verified_at = proof_url, timezone.now()
    link.save(update_fields=["proof_url", "verified_at"])
    return link


def directory_entry(user: User) -> dict[str, Any]:
    return {
        "user_id": str(user.id), "handle": user.handle, "display_name": user.display_name,
        "verified": user.kyc_level > 0,
        "device_keys": [{"kid": d.kid, "alg": "ES256", "public_key": b64u(bytes(d.public_key))}
                        for d in Device.objects.filter(user=user, status=Device.Status.ACTIVE)],
        "passkeys": [{"credential_id": b64u(bytes(c.credential_id)), "backed_up": c.backed_up}
                     for c in user.credentials.all()],
        "social": [{"platform": s.platform, "handle": s.platform_handle, "proof_url": s.proof_url}
                   for s in user.social_links.filter(verified_at__isnull=False)],
    }


def resolve(handle: str, platform: str | None = None) -> dict[str, Any]:
    """`@alice` -> Bilyon handle; `platform=x` + `@alice` -> owner of the verified X handle."""
    if platform and platform.lower() != "bilyon":
        p, h = normalize_platform_handle(platform, handle)
        link = SocialLink.objects.select_related("user").filter(
            platform=p, platform_handle=h, verified_at__isnull=False, user__is_active=True).first()
        if link is None:
            raise NotFound("No verified Bilyon account for that handle", code="HANDLE_NOT_FOUND")
        return directory_entry(link.user)
    user = User.objects.filter(handle=normalize_handle(handle), is_active=True).first()
    if user is None:
        raise NotFound("Handle not found", code="HANDLE_NOT_FOUND")
    return directory_entry(user)


def by_phone(raw: str) -> dict[str, Any]:
    from apps.accounts.phone import normalize_phone

    phone = normalize_phone(raw)
    user = User.objects.filter(phone=phone, is_active=True).first()
    if user is None:
        return {"found": False, "phone": phone, "person": None}
    return {"found": True, "phone": phone, "person": directory_entry(user)}
