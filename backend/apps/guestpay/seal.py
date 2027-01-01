"""Seals what a guest types so that the phone they borrow can only carry it, not read it from its logs or network.

The app encrypts {pin, code} to our public key with a throwaway key: ECDH P-256, HKDF-SHA256, ChaCha20-Poly1305. The
public key comes with a signature by the key that also signs offline money, which every Bilyon app already holds, so a
proxy on the seller's side can't swap in its own.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from apps.core.crypto import cose, keys
from apps.core.crypto.tokens import b64u, b64u_decode
from apps.core.errors import BilyonError

_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551  # order of P-256
TYP = "bilyon.guest-key"


def _private(root: str) -> ec.EllipticCurvePrivateKey:
    scalar = int.from_bytes(keys._derive(root, "guest-seal") + keys._derive(root, "guest-seal-2"), "big")  # noqa: SLF001
    return ec.derive_private_key(scalar % (_N - 1) + 1, ec.SECP256R1())


def public_key() -> tuple[bytes, bytes]:
    """(65-byte point, the same signed by the server key)."""
    raw = cose.public_key_bytes(_private(keys.roots()[0]).public_key())
    return raw, cose.server_signer().sign({"v": 1, "typ": TYP, "key": raw})


def _key(shared: bytes, eph: bytes, ours: bytes, ref: uuid.UUID) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=eph + ours, info=b"bilyon-guest-v1" + ref.bytes).derive(
        shared
    )


def seal(data: dict[str, Any], ref: uuid.UUID) -> str:
    """What the app does (used by tests and kept next to `open_` so the two can't drift apart)."""
    eph = ec.generate_private_key(ec.SECP256R1())
    ours, _ = public_key()
    raw = cose.public_key_bytes(eph.public_key())
    key = _key(eph.exchange(ec.ECDH(), cose.load_public_key(ours)), raw, ours, ref)
    return b64u(raw + ChaCha20Poly1305(key).encrypt(bytes(12), json.dumps(data).encode(), ref.bytes))


def open_(sealed: str, ref: uuid.UUID) -> dict[str, Any]:
    try:
        blob = b64u_decode(sealed)
        eph = cose.load_public_key(blob[:65])
    except Exception as exc:  # noqa: BLE001
        raise BilyonError("Unreadable request", code="GUEST_UNREADABLE") from exc
    for root in keys.roots():
        priv = _private(root)
        key = _key(priv.exchange(ec.ECDH(), eph), blob[:65], cose.public_key_bytes(priv.public_key()), ref)
        try:
            out = json.loads(ChaCha20Poly1305(key).decrypt(bytes(12), blob[65:], ref.bytes))
        except (InvalidTag, ValueError):
            continue
        return out if isinstance(out, dict) else {}
    raise BilyonError("Unreadable request", code="GUEST_UNREADABLE")
