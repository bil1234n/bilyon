"""Shared fixtures. Every test runs against real PostgreSQL with committed transactions (`transactional_db`),
so the deferred ledger-balance trigger checks every money path at COMMIT, exactly as in production."""
from __future__ import annotations

import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from django.http import HttpResponse
from rest_framework.test import APIClient

from apps.accounts import deviceproof
from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u
from apps.offline import services as offline_svc
from tests.softauthn import SoftAuthenticator


@pytest.fixture(autouse=True)
def _db(transactional_db: None) -> None:
    """All tests commit for real (see module docstring)."""


@pytest.fixture(autouse=True)
def _reset_hooks() -> Any:
    from django.core.cache import cache

    from apps.fx.rates import set_rate_provider
    from apps.social.services import set_fetcher

    cache.clear()  # throttles and used-nonce memory
    yield
    set_rate_provider(None)
    set_fetcher(None)


class Api:
    """Thin JSON wrapper over DRF's APIClient (httpx-like call style)."""

    def __init__(self) -> None:
        self.c = APIClient()

    @staticmethod
    def _wrap(r: HttpResponse) -> HttpResponse:
        r.text = r.content.decode()  # type: ignore[attr-defined]
        return r

    def post(self, path: str, json: Any = None, headers: dict[str, str] | None = None) -> HttpResponse:
        return self._wrap(self.c.post(path, json, format="json", headers=headers or {}))

    def patch_json(self, path: str, json: Any = None, headers: dict[str, str] | None = None) -> HttpResponse:
        return self._wrap(self.c.patch(path, json, format="json", headers=headers or {}))

    def delete(self, path: str, headers: dict[str, str] | None = None) -> HttpResponse:
        return self._wrap(self.c.delete(path, headers=headers or {}))

    def get(self, path: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None
            ) -> HttpResponse:
        return self._wrap(self.c.get(path, params or {}, headers=headers or {}))


@pytest.fixture
def client() -> Api:
    return Api()


@dataclass
class TestUser:
    __test__ = False
    id: str
    handle: str
    token: str
    authn: SoftAuthenticator

    @property
    def h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def idem(self, key: str | None = None) -> dict[str, str]:
        return {**self.h, "Idempotency-Key": key or f"k-{secrets.token_hex(8)}"}


def register_user(client: Api, handle: str) -> TestUser:
    authn = SoftAuthenticator()
    r = client.post("/v1/auth/register/options", {"handle": handle, "display_name": handle.title()})
    assert r.status_code == 200, r.text
    opts = r.json()
    r = client.post("/v1/auth/register/verify", {"challenge_id": opts["challenge_id"],
                                                 "credential": authn.create(opts["public_key"])})
    assert r.status_code == 200, r.text
    body = r.json()
    return TestUser(id=body["user"]["id"], handle=handle, token=body["session_token"], authn=authn)


def fund(client: Api, user: TestUser, currency: str, amount: int) -> None:
    r = client.post("/v1/sandbox/deposits", {"currency": currency, "amount": amount}, headers=user.idem())
    assert r.status_code == 200, r.text


def balance(client: Api, user: TestUser, currency: str, kind: str = "USER_WALLET") -> int:
    for a in client.get("/v1/me", headers=user.h).json()["accounts"]:
        if a["currency"] == currency and a["kind"] == kind:
            return int(a["balance"])
    return 0


def step_up(client: Api, user: TestUser, intent: dict[str, Any]) -> str:
    r = client.post("/v1/auth/step-up/options", {"intent": intent}, headers=user.h)
    assert r.status_code == 200, r.text
    opts = r.json()
    r = client.post("/v1/auth/step-up/verify", {"challenge_id": opts["challenge_id"],
                                                "credential": user.authn.get(opts["public_key"])}, headers=user.h)
    assert r.status_code == 200, r.text
    return r.json()["step_up_token"]


def confirmed(client: Api, user: TestUser, path: str, json: Any, headers: dict[str, str] | None = None
              ) -> HttpResponse:
    """POST, confirm with the passkey when the server asks, POST again (what the app does)."""
    h = headers or user.idem()
    r = client.post(path, json, headers=h)
    if r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED":
        r = client.post(path, json, headers={**h, "X-Step-Up-Token": step_up(
            client, user, r.json()["error"]["detail"]["intent"])})
    return r


def socket_ticket(client: Api, user: TestUser) -> str:
    r = client.post("/v1/realtime/ticket", {}, headers=user.h)
    assert r.status_code == 200, r.text
    return r.json()["ticket"]


@pytest.fixture
def alice(client: Api) -> TestUser:
    return register_user(client, "alice")


@pytest.fixture
def bob(client: Api) -> TestUser:
    return register_user(client, "bob")


@pytest.fixture
def carol(client: Api) -> TestUser:
    return register_user(client, "carol")


class SoftDevice:
    """Simulated Secure Enclave / Keystore key that mints offline payment tokens."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.public_raw = cose.public_key_bytes(self.key.public_key())
        self.kid = cose.kid_for(self.public_raw)
        self.seq = 0

    def mint(self, allowance_id: str, payee_id: str, amount: int, currency: str, *, seq: int | None = None,
             nonce: bytes | None = None, iat: int | None = None, oid: bytes | None = None) -> bytes:
        if seq is None:
            self.seq += 1
            seq = self.seq
        now = iat or int(time.time())
        return cose.sign1({"v": 1, "typ": offline_svc.TOKEN_TYP, "aid": uuid.UUID(allowance_id).bytes, "seq": seq,
                           "nonce": nonce or offline_svc.new_nonce(), "payee": uuid.UUID(payee_id).bytes,
                           "amt": amount, "ccy": currency, "iat": now, "exp": now + 3600,
                           **({"oid": oid} if oid else {})}, self.key, self.kid)

    @property
    def public_b64(self) -> str:
        return b64u(self.public_raw)

    def fields(self, user_id: str, name: str = "Pixel") -> dict[str, str]:
        """Registration body: the key plus proof that we hold its private half."""
        text = deviceproof.possession_text("offline", user_id, self.public_b64)
        sig = self.key.sign(text, ec.ECDSA(hashes.SHA256()))
        return {"name": name, "public_key": self.public_b64, "proof": b64u(cose.der_to_raw(sig))}
