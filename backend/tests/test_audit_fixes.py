"""Regression tests for gaps found in the December audit."""
from __future__ import annotations

from tests.conftest import Api, TestUser, balance, fund, step_up


def test_large_payment_link_requires_step_up(client: Api, alice: TestUser) -> None:
    """Escrowing money behind a bearer link used to skip the biometric / PIN check entirely."""
    fund(client, alice, "ETB", 200_000)
    body = {"amount": 60_000, "currency": "ETB", "ttl_seconds": 3600, "memo": "big"}
    r = client.post("/v1/links", body, headers=alice.idem("link-big-0001"))
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED"
    assert balance(client, alice, "ETB") == 200_000  # nothing escrowed
    tok = step_up(client, alice, r.json()["error"]["detail"]["intent"])
    r = client.post("/v1/links", body, headers={**alice.idem("link-big-0001"), "X-Step-Up-Token": tok})
    assert r.status_code == 201, r.text
    # The grant is bound to that idempotency key: it cannot fund a second link.
    r = client.post("/v1/links", body, headers={**alice.idem("link-big-0002"), "X-Step-Up-Token": tok})
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_MISMATCH"


def test_small_link_still_frictionless(client: Api, alice: TestUser) -> None:
    fund(client, alice, "ETB", 10_000)
    r = client.post("/v1/links", {"amount": 500, "currency": "ETB", "ttl_seconds": 3600, "memo": ""},
                    headers=alice.idem())
    assert r.status_code == 201
