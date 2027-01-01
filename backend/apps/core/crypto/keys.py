"""One root secret, many keys.

Every use of a secret gets its own 256-bit key, derived with HKDF-SHA256 and a purpose label, so a token minted for
one purpose can never be accepted for another and a leak of one derived key says nothing about the rest.

Rotation: set the new root as BILYON_SESSION_SECRET and move the old one to BILYON_SESSION_SECRET_PREVIOUS (comma
separated). New tokens are signed with the new root; old ones keep verifying until they expire.
"""
from __future__ import annotations

import hashlib
import hmac
from functools import lru_cache

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings


@lru_cache(maxsize=512)
def _derive(root: str, label: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"bilyon-v1", info=label.encode()).derive(root.encode())


def roots() -> list[str]:
    """Current root first, then any retired ones still accepted for verification."""
    b = settings.BILYON
    return [b["SESSION_SECRET"], *b.get("SESSION_SECRET_PREVIOUS", [])]


def subkey(label: str) -> bytes:
    return _derive(roots()[0], label)


def mac(label: str, msg: bytes) -> bytes:
    return hmac.new(subkey(label), msg, hashlib.sha256).digest()


def mac_ok(label: str, msg: bytes, tag: bytes) -> bool:
    return any(hmac.compare_digest(hmac.new(_derive(r, label), msg, hashlib.sha256).digest(), tag) for r in roots())
