"""COSE_Sign1 (RFC 9052) with ES256 over P-256, plus key helpers.

COSE_Sign1 = #6.18([ protected: bstr .cbor {1: -7, 4: kid}, unprotected: {}, payload: bstr, signature: bstr(64) ])
Sig_structure = ["Signature1", protected, external_aad = h'', payload]
Signatures are raw r||s (32 bytes each), as COSE requires - not DER.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable
from typing import Any

import cbor2
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature

ALG_ES256 = -7
COSE_SIGN1_TAG = 18


class CoseError(Exception):
    pass


def load_private_key_pem(pem: str) -> ec.EllipticCurvePrivateKey:
    pem = pem.strip().strip('"').replace("\\n", "\n")  # tolerate single-line PEMs from env files
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("Signing key must be a P-256 private key")
    return key


def public_key_bytes(pub: ec.EllipticCurvePublicKey) -> bytes:
    return pub.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def load_public_key(raw: bytes) -> ec.EllipticCurvePublicKey:
    if len(raw) != 65 or raw[0] != 0x04:
        raise CoseError("Public key must be a 65-byte uncompressed P-256 point")
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    except ValueError as exc:
        raise CoseError("Invalid P-256 point") from exc


def kid_for(raw_pub: bytes) -> str:
    return hashlib.sha256(raw_pub).hexdigest()[:32]


def der_to_raw(der: bytes) -> bytes:
    r, s = decode_dss_signature(der)
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def raw_to_der(raw: bytes) -> bytes:
    if len(raw) != 64:
        raise CoseError("ES256 signature must be 64 bytes")
    return encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))


def _sig_structure(protected: bytes, payload: bytes) -> bytes:
    return cbor2.dumps(["Signature1", protected, b"", payload])


def sign1(payload: dict[str, Any], key: ec.EllipticCurvePrivateKey, kid: str) -> bytes:
    protected = cbor2.dumps({1: ALG_ES256, 4: kid.encode()})
    body = cbor2.dumps(payload)
    der = key.sign(_sig_structure(protected, body), ec.ECDSA(hashes.SHA256()))
    return cbor2.dumps(cbor2.CBORTag(COSE_SIGN1_TAG, [protected, {}, body, der_to_raw(der)]))


def parse_sign1(data: bytes) -> tuple[dict[Any, Any], bytes, dict[str, Any], bytes, bytes]:
    """Returns (protected_header, protected_bytes, payload, payload_bytes, raw_signature) without verifying."""
    try:
        obj = cbor2.loads(data)
    except Exception as exc:  # noqa: BLE001
        raise CoseError("Malformed CBOR") from exc
    if isinstance(obj, cbor2.CBORTag):
        if obj.tag != COSE_SIGN1_TAG:
            raise CoseError("Not a COSE_Sign1 object")
        obj = obj.value
    if not (isinstance(obj, (list, tuple)) and len(obj) == 4):  # cbor2 decodes tagged arrays as tuples
        raise CoseError("COSE_Sign1 must be a 4-element array")
    protected_b, _unprotected, payload_b, sig = obj
    if not all(isinstance(x, bytes) for x in (protected_b, payload_b, sig)):
        raise CoseError("COSE_Sign1 fields have wrong types")
    try:
        header = cbor2.loads(protected_b)
        payload = cbor2.loads(payload_b)
    except Exception as exc:  # noqa: BLE001
        raise CoseError("Malformed protected header or payload") from exc
    if not isinstance(header, dict) or header.get(1) != ALG_ES256:
        raise CoseError("Unsupported COSE algorithm")
    if not isinstance(payload, dict):
        raise CoseError("Payload must be a map")
    return header, protected_b, payload, payload_b, sig


def verify1(data: bytes, pub: ec.EllipticCurvePublicKey) -> tuple[dict[Any, Any], dict[str, Any]]:
    header, protected_b, payload, payload_b, sig = parse_sign1(data)
    try:
        pub.verify(raw_to_der(sig), _sig_structure(protected_b, payload_b), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as exc:
        raise CoseError("Bad signature") from exc
    return header, payload


class ServerSigner:
    """Signs with one key. While it is being replaced a second one counts too: `others` (the next or the previous key,
    announced to phones) and `leaked` (phones are told nothing; only money they already hold can still be settled,
    which is safe because every allowance is compared with our own record of it)."""

    def __init__(self, pem: str, others: Iterable[str] = (), leaked: Iterable[str] = ()) -> None:
        self.key = load_private_key_pem(pem)
        self.public_raw = public_key_bytes(self.key.public_key())
        self.kid = kid_for(self.public_raw)
        self.others = {kid_for(raw): raw for raw in map(_public_raw, others)}
        self._leaked = {kid_for(raw): raw for raw in map(_public_raw, leaked)}

    @property
    def announced(self) -> dict[str, Any]:
        from apps.core.crypto.tokens import b64u

        return {"alg": "ES256", "kid": self.kid, "public_key": b64u(self.public_raw),
                "others": [{"kid": k, "public_key": b64u(raw)} for k, raw in self.others.items() if k != self.kid]}

    def sign(self, payload: dict[str, Any]) -> bytes:
        return sign1(payload, self.key, self.kid)

    def verify(self, data: bytes) -> dict[str, Any]:
        kid = parse_sign1(data)[0].get(4)
        name = kid.decode(errors="replace") if isinstance(kid, bytes) else ""
        raw = {**self._leaked, **self.others, self.kid: self.public_raw}.get(name)
        if raw is None:
            raise CoseError("Unknown server key id")
        return verify1(data, load_public_key(raw))[1]


def _public_raw(pem: str) -> bytes:
    """From a public key, or from a private one so an old setting can simply be moved over."""
    text = pem.strip().replace("\\n", "\n").encode()
    if b"PRIVATE" in text:
        return public_key_bytes(load_private_key_pem(text.decode()).public_key())
    key = serialization.load_pem_public_key(text)
    if not isinstance(key, ec.EllipticCurvePublicKey):
        raise CoseError("The server's signing keys are P-256 keys")
    return public_key_bytes(key)


_signer: ServerSigner | None = None


def server_signer() -> ServerSigner:
    global _signer
    if _signer is None:
        from django.conf import settings

        b = settings.BILYON
        _signer = ServerSigner(b["SERVER_SIGNING_KEY_PEM"], b["SERVER_SIGNING_KEYS_OTHER"], b["SERVER_SIGNING_KEYS_LEAKED"])
    return _signer


def reset_server_signer() -> None:
    """Testing hook: forget the cached signer after the configured key changes."""
    global _signer
    _signer = None
