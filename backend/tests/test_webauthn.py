from __future__ import annotations

from typing import Any

from tests.conftest import Api, TestUser, balance, fund, register_user, step_up
from tests.softauthn import SoftAuthenticator


def _login(client: Api, user: TestUser, **kw: object) -> Any:
    r = client.post("/v1/auth/login/options", json={"handle": user.handle})
    opts = r.json()
    return client.post("/v1/auth/login/verify", json={"challenge_id": opts["challenge_id"],
                                                            "credential": user.authn.get(opts["public_key"], **kw)})


def test_register_creates_user_wallet_and_session(client: Api, alice: TestUser) -> None:
    r = client.get("/v1/me", headers=alice.h)
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["handle"] == "alice"
    assert [(a["kind"], a["currency"], a["balance"]) for a in body["accounts"]] == [("USER_WALLET", "ETB", 0)]


def test_duplicate_handle_rejected(client: Api, alice: TestUser) -> None:
    r = client.post("/v1/auth/register/options", json={"handle": "@Alice", "display_name": "x"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "HANDLE_TAKEN"


def test_login_and_counter(client: Api, alice: TestUser) -> None:
    r = _login(client, alice)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["handle"] == "alice"
    # A cloned authenticator replays an old counter -> rejected.
    r = _login(client, alice, counter=1)
    assert r.status_code == 401 and r.json()["error"]["code"] == "WEBAUTHN_ASSERTION_FAILED"


def test_wrong_origin_and_missing_uv_rejected(client: Api, alice: TestUser) -> None:
    r = _login(client, alice, origin="https://evil.example")
    assert r.status_code == 401
    r = _login(client, alice, uv=False)
    assert r.status_code == 401


def test_registration_without_user_verification_rejected(client: Api) -> None:
    authn = SoftAuthenticator()
    opts = (client.post("/v1/auth/register/options", json={"handle": "nouv", "display_name": "n"})).json()
    r = client.post("/v1/auth/register/verify", json={"challenge_id": opts["challenge_id"],
                                                            "credential": authn.create(opts["public_key"], uv=False)})
    assert r.status_code == 401


def test_challenge_is_single_use_even_after_failure(client: Api, alice: TestUser) -> None:
    opts = (client.post("/v1/auth/login/options", json={"handle": "alice"})).json()
    bad = alice.authn.get(opts["public_key"], origin="https://evil.example")
    assert (client.post("/v1/auth/login/verify", json={"challenge_id": opts["challenge_id"],
                                                             "credential": bad})).status_code == 401
    good = alice.authn.get(opts["public_key"])
    r = client.post("/v1/auth/login/verify", json={"challenge_id": opts["challenge_id"], "credential": good})
    assert r.status_code == 401 and r.json()["error"]["code"] == "CHALLENGE_REPLAYED"


def test_other_users_credential_cannot_step_up(client: Api, alice: TestUser, bob: TestUser
                                                     ) -> None:
    opts = (client.post("/v1/auth/step-up/options", json={"intent": {"x": 1}}, headers=alice.h)).json()
    r = client.post("/v1/auth/step-up/verify", headers=alice.h, json={
        "challenge_id": opts["challenge_id"], "credential": bob.authn.get(opts["public_key"])})
    assert r.status_code == 401


def test_large_transfer_requires_intent_bound_step_up(client: Api, alice: TestUser,
                                                            bob: TestUser) -> None:
    fund(client, alice, "ETB", 200_000)
    body = {"to_handle": "bob", "amount": 60_000, "currency": "ETB"}
    hdr = alice.idem("big-transfer-0001")
    r = client.post("/v1/transfers", json=body, headers=hdr)
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED"
    intent = r.json()["error"]["detail"]["intent"]

    # A step-up for a different amount does not authorise this one.
    wrong = step_up(client, alice, {**intent, "amount": 1})
    r = client.post("/v1/transfers", json=body, headers={**hdr, "X-Step-Up-Token": wrong})
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_MISMATCH"

    token = step_up(client, alice, intent)
    r = client.post("/v1/transfers", json=body, headers={**hdr, "X-Step-Up-Token": token})
    assert r.status_code == 201, r.text
    assert balance(client, bob, "ETB") == 60_000


def test_new_user_can_register_second_device_handle(client: Api) -> None:
    u = register_user(client, "dave_99")
    assert u.handle == "dave_99"
