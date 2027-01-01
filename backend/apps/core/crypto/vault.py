"""Encryption at rest (AES-256-GCM) for data we must be able to read back: ID numbers, ID photos, 2FA secrets and
connector credentials. A database dump on its own is unreadable.

Format: 0x01 | key id (4) | nonce (12) | ciphertext+tag. The `context` is authenticated but not stored: it names the
row and column, so a sealed value copied into another row fails to open.
"""
from __future__ import annotations

import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

from apps.core.crypto.keys import _derive
from apps.core.crypto.tokens import b64u, b64u_decode

VERSION = b"\x01"


class SealError(Exception):
    pass


def _roots() -> list[str]:
    b = settings.BILYON
    current = b.get("DATA_KEY") or b["SESSION_SECRET"]
    return [current, *b.get("DATA_KEY_PREVIOUS", [])]


def _key(root: str) -> tuple[bytes, bytes]:
    key = _derive(root, "data-at-rest")
    return hashlib.sha256(b"kid" + key).digest()[:4], key


def seal(data: bytes, context: str) -> bytes:
    kid, key = _key(_roots()[0])
    nonce = os.urandom(12)
    return VERSION + kid + nonce + AESGCM(key).encrypt(nonce, data, context.encode())


def open_(blob: bytes, context: str) -> bytes:
    if len(blob) < 33 or blob[:1] != VERSION:
        raise SealError("Not a sealed value")
    kid, nonce, body = blob[1:5], blob[5:17], blob[17:]
    for root in _roots():
        rid, key = _key(root)
        if rid == kid:
            try:
                return AESGCM(key).decrypt(nonce, body, context.encode())
            except InvalidTag as exc:
                raise SealError("Sealed value was changed or moved") from exc
    raise SealError("Unknown data key")


def seal_text(text: str, context: str) -> str:
    return "s1." + b64u(seal(text.encode(), context))


def open_text(value: str, context: str) -> str:
    """Values written before encryption was introduced pass through; re-saving them seals them."""
    if not value.startswith("s1."):
        return value
    return open_(b64u_decode(value[3:]), context).decode()
