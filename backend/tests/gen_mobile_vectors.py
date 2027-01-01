"""Values made by the server code that the app's own code must reproduce byte for byte (mobile Jest suite).

    cd backend && DJANGO_SETTINGS_MODULE=config.settings.test python -m tests.gen_mobile_vectors \\
        > ../mobile/__tests__/fixtures/cose_vectors.json
"""
from __future__ import annotations

import json
import uuid

import django
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

django.setup()

from apps.accounts import deviceproof  # noqa: E402
from apps.core.crypto import cose  # noqa: E402
from apps.core.crypto.tokens import b64u  # noqa: E402
from apps.guestpay import seal  # noqa: E402


def signed_requests() -> dict[str, str]:
    """`<time>` and `<nonce>` are filled in by the test from the header the app produced."""
    at, nonce = 1_111_111_111, "NONCE-NONCE-NONCE"

    def marked(text: bytes) -> str:
        return text.decode().replace(str(at), "<time>").replace(nonce, "<nonce>")

    path, token = "/v1/transfers?x=1", "session-token"
    body = '{"to_handle":"liya","amount":12000,"currency":"ETB"}'
    return {
        "method": "POST", "path": path, "body": body, "token": token,
        "write": marked(deviceproof.write_text("POST", path, at, nonce, body.encode(), token)),
        "write_before_sign_in": marked(deviceproof.write_text("POST", "/v1/auth/pin/login", at, nonce, b"", None)),
        "read": marked(deviceproof.read_text(at, token)),
        "enrol": deviceproof.enroll_text("android-1", "KEY", "ticket-1").decode()}


def sealed_pin() -> dict[str, str]:
    ref = uuid.UUID("7b0c2f0e-5b8f-4c1c-9d0a-3f6b0f4a1e22")
    scalar = int("1f2e3d4c5b6a79880102030405060708090a0b0c0d0e0f101112131415161718", 16)
    server, eph = ec.generate_private_key(ec.SECP256R1()), ec.derive_private_key(scalar, ec.SECP256R1())
    ours, raw = cose.public_key_bytes(server.public_key()), cose.public_key_bytes(eph.public_key())
    key = seal._key(eph.exchange(ec.ECDH(), server.public_key()), raw, ours, ref)
    plain = json.dumps({"pin": "705316", "code": "123456"}, separators=(",", ":")).encode()
    return {"payment_id": str(ref), "server_key": b64u(ours), "ephemeral": f"{scalar:064x}", "pin": "705316",
            "code": "123456", "sealed": b64u(raw + ChaCha20Poly1305(key).encrypt(bytes(12), plain, ref.bytes))}


def main() -> None:
    server = ec.generate_private_key(ec.SECP256R1())
    server_pub = cose.public_key_bytes(server.public_key())
    server_kid = cose.kid_for(server_pub)
    device = ec.generate_private_key(ec.SECP256R1())
    device_pub = cose.public_key_bytes(device.public_key())
    device_kid = cose.kid_for(device_pub)
    aid, payer, payee = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    iat = 1_900_000_000
    allowance = cose.sign1({"v": 1, "typ": "bilyon.allowance", "aid": aid.bytes, "uid": payer.bytes,
                            "kid": device_kid, "dpk": device_pub, "ccy": "USD", "cap": 10_000,
                            "iat": iat, "exp": iat + 72 * 3600}, server, server_kid)
    token = cose.sign1({"v": 1, "typ": "bilyon.offline-pay", "aid": aid.bytes, "seq": 1,
                        "nonce": bytes(range(16)), "payee": payee.bytes, "amt": 1_234, "ccy": "USD",
                        "iat": iat + 60, "exp": iat + 3660}, device, device_kid)
    print(json.dumps({
        "server_kid": server_kid, "server_public_key": b64u(server_pub),
        "device_kid": device_kid, "device_public_key": b64u(device_pub),
        "allowance_id": str(aid), "payer_id": str(payer), "payee_id": str(payee), "now": iat + 120,
        "allowance": b64u(allowance), "token": b64u(token),
        "requests": signed_requests(), "guest": sealed_pin(),
    }, indent=2))


if __name__ == "__main__":
    main()
