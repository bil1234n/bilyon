"""A phone as the server sees it: two P-256 keys (device key, fingerprint/face key) and signed requests. The mobile
app does the same in src/auth/deviceAuth.ts; tests/gen_mobile_vectors.py keeps the two in step."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.http import HttpResponse
from rest_framework.test import APIClient

from apps.accounts import deviceproof
from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u, intent_hash


class SoftKey:
    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.raw = cose.public_key_bytes(self.key.public_key())
        self.b64 = b64u(self.raw)

    def sign(self, text: bytes) -> bytes:
        return cose.der_to_raw(self.key.sign(text, ec.ECDSA(hashes.SHA256())))

    def sig(self, text: bytes) -> str:
        return b64u(self.sign(text))


class SoftPhone:
    def __init__(self, number: str = "", device_id: str = "device-aaaa-1", name: str = "Pixel 8") -> None:
        self.number, self.device_id, self.name = number, device_id, name
        self.device, self.bio = SoftKey(), SoftKey()
        self.token: str | None = None
        self.user: dict[str, Any] = {}
        self.c = APIClient()

    # --- signed HTTP -------------------------------------------------------------------------------------------
    def proof(self, method: str, path: str, body: bytes = b"", *, ts: int | None = None, nonce: str | None = None,
              token: str | None = "") -> str:
        ts, nonce = ts or int(time.time()), nonce or secrets.token_urlsafe(18)
        token = self.token if token == "" else token
        text = deviceproof.write_text(method, path, ts, nonce, body, token)
        return f"v1;t={ts};n={nonce};s={self.device.sig(text)}"

    def request(self, method: str, path: str, data: Any = None, headers: dict[str, str] | None = None
                ) -> HttpResponse:
        body = b"" if data is None else json.dumps(data).encode()
        h = {"Bilyon-Proof": self.proof(method, path, body), **(headers or {})}
        if self.token and "Authorization" not in h:
            h["Authorization"] = f"Bearer {self.token}"
        r = self.c.generic(method, path, body, content_type="application/json", headers=h)
        r.text = r.content.decode()  # type: ignore[attr-defined]
        return r

    def get(self, path: str, headers: dict[str, str] | None = None) -> HttpResponse:
        ts = int(time.time())
        read = f"r1;t={ts};s={self.device.sig(deviceproof.read_text(ts, self.token or ''))}"
        return self.request("GET", path, None, {"Bilyon-Proof": read, **(headers or {})})

    def post(self, path: str, data: Any = None, headers: dict[str, str] | None = None) -> HttpResponse:
        return self.request("POST", path, data if data is not None else {}, headers)

    def patch(self, path: str, data: Any) -> HttpResponse:
        return self.request("PATCH", path, data)

    def delete(self, path: str) -> HttpResponse:
        return self.request("DELETE", path)

    # --- signing in ----------------------------------------------------------------------------------------------
    def ticket(self, purpose: str = "sign_in") -> str:
        r = self.post("/v1/auth/phone/start", {"phone": self.number, "purpose": purpose})
        assert r.status_code == 200, r.text
        o = r.json()
        r = self.post("/v1/auth/phone/verify", {"otp_id": o["otp_id"], "code": o["dev_code"]})
        assert r.status_code == 200, r.text
        return r.json()["ticket"]

    def enrol_fields(self, ticket: str) -> dict[str, Any]:
        text = deviceproof.enroll_text(self.device_id, self.device.b64, ticket)
        return {"ticket": ticket, "device_id": self.device_id, "device_key": self.device.b64,
                "device_proof": self.device.sig(text), "device_name": self.name, "platform": "android",
                "key_level": "tee"}

    def _adopt(self, r: HttpResponse) -> dict[str, Any]:
        assert r.status_code in (200, 201), r.text
        out = r.json()
        self.token, self.user = out["session_token"], out["user"]
        return out

    def signup(self, handle: str, pin: str = "482915", name: str | None = None) -> dict[str, Any]:
        return self._adopt(self.post("/v1/auth/phone/register", {
            **self.enrol_fields(self.ticket()), "handle": handle, "display_name": name or handle.title(), "pin": pin}))

    def enrol(self, pin: str) -> dict[str, Any]:
        return self._adopt(self.post("/v1/auth/phone/enroll", {**self.enrol_fields(self.ticket()), "pin": pin}))

    def reset(self, new_pin: str) -> dict[str, Any]:
        return self._adopt(self.post("/v1/auth/pin/reset", {**self.enrol_fields(self.ticket("reset_pin")),
                                                             "new_pin": new_pin}))

    def try_pin(self, pin: str) -> HttpResponse:
        self.token = None
        return self.post("/v1/auth/pin/login", {"phone": self.number, "device_id": self.device_id, "pin": pin})

    def login(self, pin: str = "482915") -> dict[str, Any]:
        return self._adopt(self.try_pin(pin))

    def bio_login(self) -> HttpResponse:
        self.token = None
        ts, nonce, path = int(time.time()), secrets.token_urlsafe(18), "/v1/auth/bio/login"
        text = f"bilyon-bio-login-v1\n{self.device_id}\n{ts}\n{nonce}".encode()
        data = {"phone": self.number, "device_id": self.device_id, "signature": self.bio.sig(text)}
        return self.request("POST", path, data, {"Bilyon-Proof": self.proof(
            "POST", path, json.dumps(data).encode(), ts=ts, nonce=nonce)})

    # --- confirming ------------------------------------------------------------------------------------------------
    def pin_grant(self, intent: dict[str, Any], pin: str = "482915", prior: str | None = None) -> str:
        r = self.post("/v1/auth/step-up/pin", {"intent": intent, "pin": pin, "prior": prior})
        assert r.status_code == 200, r.text
        return r.json()["step_up_token"]

    def bio_grant(self, intent: dict[str, Any], prior: str | None = None) -> str:
        ts = int(time.time())
        sig = self.bio.sig(f"bilyon-stepup-v1\n{intent_hash(intent)}\n{ts}".encode())
        r = self.post("/v1/auth/step-up/bio", {"intent": intent, "ts": ts, "signature": sig, "prior": prior})
        assert r.status_code == 200, r.text
        return r.json()["step_up_token"]

    def confirmed(self, method: str, path: str, data: Any = None, headers: dict[str, str] | None = None,
                  pin: str = "482915") -> HttpResponse:
        """Do it, confirm with the PIN when asked, do it again: what the app's `withStepUp` does."""
        r = self.request(method, path, data, headers)
        if r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED":
            grant = self.pin_grant(r.json()["error"]["detail"]["intent"], pin)
            r = self.request(method, path, data, {**(headers or {}), "X-Step-Up-Token": grant})
        return r

    def enable_bio(self, pin: str = "482915") -> HttpResponse:
        text = deviceproof.possession_text("bio", self.user["id"], self.bio.b64)
        return self.confirmed("POST", "/v1/me/biometrics", {"public_key": self.bio.b64,
                                                            "proof": self.bio.sig(text)}, pin=pin)

    def idem(self, key: str | None = None) -> dict[str, str]:
        return {"Idempotency-Key": key or f"k-{secrets.token_hex(8)}"}

    def fund(self, currency: str, amount: int) -> None:
        r = self.post("/v1/sandbox/deposits", {"currency": currency, "amount": amount}, self.idem())
        assert r.status_code == 200, r.text

    def balance(self, currency: str = "ETB", kind: str = "USER_WALLET") -> int:
        return next((a["balance"] for a in self.get("/v1/me").json()["accounts"]
                     if a["currency"] == currency and a["kind"] == kind), 0)


def body_hash(body: bytes) -> str:
    return b64u(hashlib.sha256(body).digest())
