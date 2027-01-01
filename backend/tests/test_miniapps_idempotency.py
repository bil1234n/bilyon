from __future__ import annotations

import time

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from apps.core.crypto import cose
from apps.core.crypto.tokens import b64u
from apps.miniapps.services import canonical_intent
from tests.conftest import Api, TestUser, balance, confirmed, fund


def _sign(key: ec.EllipticCurvePrivateKey, fields: dict) -> str:
    return b64u(cose.der_to_raw(key.sign(canonical_intent(fields), ec.ECDSA(hashes.SHA256()))))


def test_mini_app_signed_intent_flow(client: Api, alice: TestUser, bob: TestUser) -> None:
    merchant_key = ec.generate_private_key(ec.SECP256R1())
    app = (client.post("/v1/miniapps", headers=bob.h, json={
        "name": "Bob's Coffee", "public_key": b64u(cose.public_key_bytes(merchant_key.public_key()))})).json()
    fields = {"app_id": app["id"], "external_ref": "order-42", "amount": 450, "currency": "ETB", "memo": "flat white",
              "expires_at": int(time.time()) + 300}
    bad = client.post(f"/v1/miniapps/{app['id']}/intents", json={**fields, "amount": 1,
                                                                        "signature": _sign(merchant_key, fields)})
    assert bad.status_code == 403 and bad.json()["error"]["code"] == "MINIAPP_BAD_SIGNATURE"
    r = client.post(f"/v1/miniapps/{app['id']}/intents", json={**fields, "signature": _sign(merchant_key, fields)})
    assert r.status_code == 201, r.text
    intent = r.json()

    fund(client, alice, "ETB", 1_000)
    shown = (client.get(f"/v1/miniapps/intents/{intent['id']}", headers=alice.h)).json()
    assert shown["app_name"] == "Bob's Coffee" and shown["status"] == "PENDING"
    r = client.post(f"/v1/miniapps/intents/{intent['id']}/approve", headers=alice.h)
    assert r.json()["error"]["code"] == "STEP_UP_REQUIRED"  # the mini-app started it, so the user always confirms
    r = confirmed(client, alice, f"/v1/miniapps/intents/{intent['id']}/approve", None)
    assert r.status_code == 200 and r.json()["status"] == "APPROVED"
    r = client.post(f"/v1/miniapps/intents/{intent['id']}/approve", headers=alice.h)
    assert r.status_code == 200  # double-tap safe
    assert balance(client, alice, "ETB") == 550
    assert balance(client, bob, "ETB") == 450


def test_idempotency_semantics(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, alice, "ETB", 10_000)
    body = {"to_handle": "bob", "amount": 1_000, "currency": "ETB"}
    r = client.post("/v1/transfers", json=body, headers=alice.h)
    assert r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    h = alice.idem("same-key-123")
    r1 = client.post("/v1/transfers", json=body, headers=h)
    r2 = client.post("/v1/transfers", json=body, headers=h)
    assert r1.status_code == 201 and r2.status_code == 200
    assert r1.json()["entry_id"] == r2.json()["entry_id"] and r2.json()["idempotent_replay"]
    r3 = client.post("/v1/transfers", json={**body, "amount": 9}, headers=h)
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert balance(client, bob, "ETB") == 1_000


def test_concurrent_retries_settle_once(client: Api, alice: TestUser, bob: TestUser) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from django.db import connection

    fund(client, alice, "ETB", 10_000)
    h = alice.idem("burst-key-999")

    def attempt(_: int):  # each thread = separate DB connection, like separate API workers
        try:
            return Api().post("/v1/transfers", headers=h, json={"to_handle": "bob", "amount": 700, "currency": "ETB"})
        finally:
            connection.close()

    with ThreadPoolExecutor(6) as pool:
        rs = list(pool.map(attempt, range(6)))
    assert all(r.status_code in (200, 201) for r in rs), [r.text for r in rs]
    assert len({r.json()["entry_id"] for r in rs}) == 1
    assert balance(client, bob, "ETB") == 700


def test_insufficient_and_unknown_recipient(client: Api, alice: TestUser) -> None:
    r = client.post("/v1/transfers", headers=alice.idem(), json={"to_handle": "ghost", "amount": 1,
                                                                       "currency": "ETB"})
    assert r.status_code == 404
    client.post("/v1/auth/register/options", json={"handle": "zed", "display_name": "z"})
    r = client.post("/v1/transfers", headers=alice.idem(), json={"to_handle": "alice", "amount": 1,
                                                                       "currency": "ETB"})
    assert r.json()["error"]["code"] == "SELF_TRANSFER"
