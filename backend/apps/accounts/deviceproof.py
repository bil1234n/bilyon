"""Requests signed by the phone itself.

A session token is only half of a sign-in. When a phone signs in it also shows a P-256 key that was generated inside
its security chip and can't be copied out. From then on every request carries a signature by that key, so a token
stolen from a log, a proxy, a backup or malware is useless anywhere else.

Header (writes: POST, PUT, PATCH, DELETE):
    Bilyon-Proof: v1;t=<unix seconds>;n=<nonce>;s=<base64url r||s>
    signed text, one per line: bilyon-proof-v1, METHOD, path?query, t, nonce, b64u(sha256(body)),
    b64u(sha256(token)) or "-" before sign-in
Header (reads: GET, HEAD), reusable for a few minutes so that scrolling doesn't wake the security chip each time:
    Bilyon-Proof: r1;t=<unix seconds>;s=<base64url r||s>
    signed text, one per line: bilyon-read-v1, t, b64u(sha256(token))

A write nonce works once. Clocks may differ by five minutes; the error carries the server's time so the app can
correct itself and retry.
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.core.cache import cache

from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u, b64u_decode
from apps.core.errors import BilyonError, Unauthorized

HEADER = "Bilyon-Proof"
SKEW = 300
_NONCE = re.compile(r"[A-Za-z0-9_-]{16,64}")
READS = {"GET", "HEAD", "OPTIONS"}


@dataclass(frozen=True)
class Proof:
    kind: str  # "v1" | "r1"
    ts: int
    nonce: str
    sig: bytes


def parse(header: str) -> Proof:
    try:
        kind, *rest = header.strip().split(";")
        fields = dict(part.split("=", 1) for part in rest)
        proof = Proof(kind, int(fields["t"]), fields.get("n", ""), b64u_decode(fields["s"]))
    except (KeyError, ValueError) as exc:
        raise Unauthorized("Malformed device proof", code="PROOF_INVALID") from exc
    if kind not in ("v1", "r1") or len(proof.sig) != 64 or (kind == "v1" and not _NONCE.fullmatch(proof.nonce)):
        raise Unauthorized("Malformed device proof", code="PROOF_INVALID")
    return proof


def token_hash(token: str | None) -> str:
    return b64u(hashlib.sha256(token.encode()).digest()) if token else "-"


def write_text(method: str, path: str, ts: int, nonce: str, body: bytes, token: str | None) -> bytes:
    return "\n".join(["bilyon-proof-v1", method.upper(), path, str(ts), nonce,
                      b64u(hashlib.sha256(body).digest()), token_hash(token)]).encode()


def read_text(ts: int, token: str) -> bytes:
    return f"bilyon-read-v1\n{ts}\n{token_hash(token)}".encode()


def signature_ok(public_key: bytes, text: bytes, sig: bytes) -> bool:
    try:
        cose.load_public_key(public_key).verify(cose.raw_to_der(sig), text, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, cose.CoseError):
        return False


def check_time(ts: int, window: int = SKEW) -> None:
    now = int(time.time())
    if abs(now - ts) > window:
        raise Unauthorized("Your phone's clock is off", code="PROOF_CLOCK", detail={"server_time": now})


def once(kind: str, public_key: bytes, nonce: str) -> None:
    """Remember a nonce for as long as its timestamp could still be accepted."""
    if not cache.add(f"{kind}:{cose.kid_for(public_key)}:{nonce}", 1, timeout=2 * SKEW + 60):
        raise Unauthorized("This request was already used", code="PROOF_REPLAYED")


def verify(request: Any, public_key: bytes, token: str | None) -> Proof:
    """`request` is the DRF or Django request. Raises Unauthorized unless this phone signed exactly this request."""
    raw = getattr(request, "_request", request)
    header = raw.headers.get(HEADER, "")
    if not header:
        raise Unauthorized("This request must come from your phone", code="PROOF_REQUIRED")
    proof = parse(header)
    check_time(proof.ts)
    if proof.kind == "r1":
        if raw.method not in READS or not token:
            raise Unauthorized("This request needs its own signature", code="PROOF_INVALID")
        text = read_text(proof.ts, token)
    else:
        text = write_text(raw.method, raw.get_full_path(), proof.ts, proof.nonce, raw.body, token)
    if not signature_ok(public_key, text, proof.sig):
        raise Unauthorized("This request was not signed by your phone", code="PROOF_INVALID")
    if proof.kind == "v1":
        once("proof", public_key, proof.nonce)
    return proof


def decode_key(value: str) -> bytes:
    try:
        raw = b64u_decode(value)
        cose.load_public_key(raw)
        return raw
    except Exception as exc:  # noqa: BLE001 - bad base64, wrong length or a point off the curve
        raise BilyonError("Not a valid P-256 public key", code="BAD_PUBLIC_KEY") from exc


def enroll_text(device_id: str, public_key_b64u: str, ticket: str) -> bytes:
    """What a new phone signs to prove it holds the private half of the key it registers."""
    return f"bilyon-enroll-v1\n{device_id}\n{public_key_b64u}\n{token_hash(ticket)}".encode()


def possession_text(purpose: str, user_id: Any, public_key_b64u: str) -> bytes:
    """Proof of possession when a signed-in phone adds another key (fingerprint key, offline-signing key)."""
    return f"bilyon-key-v1\n{purpose}\n{user_id}\n{public_key_b64u}".encode()


def require_possession(public_key_b64u: str, text: bytes, sig_b64u: str) -> bytes:
    raw = decode_key(public_key_b64u)
    try:
        sig = b64u_decode(sig_b64u)
    except Exception as exc:  # noqa: BLE001
        raise BilyonError("Signature must be base64url", code="BAD_KEY_PROOF") from exc
    if len(sig) != 64 or not signature_ok(raw, text, sig):
        raise BilyonError("This phone could not prove it owns the key", code="BAD_KEY_PROOF")
    return raw
