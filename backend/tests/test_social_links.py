from __future__ import annotations

from datetime import UTC, datetime, timedelta

from apps.links import services as deeplinks
from apps.links.models import PaymentLink
from apps.social import services as social
from tests.conftest import Api, SoftDevice, TestUser, balance, confirmed, fund


def test_directory_resolves_bilyon_handle_to_keys(client: Api, alice: TestUser) -> None:
    dev = SoftDevice()
    confirmed(client, alice, "/v1/devices", dev.fields(alice.id, "iPhone"))
    assert client.get("/v1/directory/@Alice").status_code == 401  # signed-in people only
    r = client.get("/v1/directory/@Alice", headers=alice.h)
    assert r.status_code == 200
    body = r.json()
    assert body["handle"] == "alice"
    assert body["device_keys"][0]["public_key"] == dev.public_b64
    assert len(body["passkeys"]) == 1
    assert (client.get("/v1/directory/nobody_here", headers=alice.h)).status_code == 404


def test_social_handle_verification(client: Api, alice: TestUser, bob: TestUser) -> None:
    r = client.post("/v1/social/links", headers=alice.h, json={"platform": "x", "handle": "@AliceOnX"})
    challenge = r.json()["challenge"]
    pages: dict[str, str] = {"https://x.com/aliceonx/status/1": f"hello {challenge} world"}

    def fake_fetch(url: str) -> str:
        return pages.get(url, "")

    social.set_fetcher(fake_fetch)
    try:
        # Proof hosted off-platform is refused before any fetch.
        r = client.post("/v1/social/links/verify", headers=alice.h, json={
            "platform": "x", "handle": "aliceonx", "proof_url": "https://evil.example/aliceonx"})
        assert r.json()["error"]["code"] == "SOCIAL_BAD_PROOF_URL"
        # Unresolved before verification.
        assert (client.get("/v1/directory/aliceonx", params={"platform": "x"}, headers=bob.h)).status_code == 404
        r = client.post("/v1/social/links/verify", headers=alice.h, json={
            "platform": "x", "handle": "aliceonx", "proof_url": "https://x.com/aliceonx/status/1"})
        assert r.status_code == 200, r.text
        r = client.get("/v1/directory/@aliceonx", params={"platform": "x"}, headers=bob.h)
        assert r.json()["handle"] == "alice"
        # Bob cannot hijack a verified handle.
        r = client.post("/v1/social/links", headers=bob.h, json={"platform": "x", "handle": "aliceonx"})
        assert r.status_code == 409
    finally:
        social.set_fetcher(None)


def test_proof_without_challenge_fails(client: Api, alice: TestUser) -> None:
    client.post("/v1/social/links", headers=alice.h, json={"platform": "github", "handle": "alice"})

    def fake_fetch(url: str) -> str:
        return "no proof here"

    social.set_fetcher(fake_fetch)
    try:
        r = client.post("/v1/social/links/verify", headers=alice.h, json={
            "platform": "github", "handle": "alice", "proof_url": "https://gist.github.com/alice/abc"})
        assert r.json()["error"]["code"] == "SOCIAL_PROOF_MISSING"
    finally:
        social.set_fetcher(None)


def test_deep_link_self_destructs(client: Api, alice: TestUser, bob: TestUser,
                                        carol: TestUser) -> None:
    fund(client, alice, "ETB", 5_000)
    key = alice.idem("link-key-0001")
    r = client.post("/v1/links", headers=key, json={"amount": 1_200, "currency": "ETB", "ttl_seconds": 600,
                                                          "memo": "lunch"})
    assert r.status_code == 201, r.text
    link = r.json()
    assert link["url"].startswith("http://localhost:8000/l/") and "#" in link["url"]
    link_id, secret = link["id"], link["url"].split("#", 1)[1]
    assert balance(client, alice, "ETB") == 3_800
    # Lost response + retry returns the same link (no double escrow) - but never the secret, which is not
    # persisted anywhere (not even in the idempotency store).
    r = client.post("/v1/links", headers=key, json={"amount": 1_200, "currency": "ETB", "ttl_seconds": 600,
                                                    "memo": "lunch"})
    assert r.json()["id"] == link_id and balance(client, alice, "ETB") == 3_800
    assert "url" not in r.json() and r.json()["secret_redacted"] is True
    from apps.core.models import IdempotencyRecord

    assert secret not in str(list(IdempotencyRecord.objects.values_list("response", flat=True)))

    r = client.post(f"/v1/links/{link_id}/claim", headers=bob.h, json={"secret": secret[:-2] + "AA"})
    assert r.status_code == 403
    r = client.post(f"/v1/links/{link_id}/claim", headers=bob.h, json={"secret": secret})
    assert r.status_code == 200 and r.json()["status"] == "claimed"
    assert balance(client, bob, "ETB") == 1_200
    r = client.post(f"/v1/links/{link_id}/claim", headers=carol.h, json={"secret": secret})
    assert r.status_code == 410 and r.json()["error"]["code"] == "LINK_DESTROYED"
    assert (client.get(f"/v1/links/{link_id}")).json()["status"] == "claimed"


def test_expired_link_refunds_creator(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, alice, "ETB", 1_000)
    link = (client.post("/v1/links", headers=alice.idem(), json={"amount": 700, "currency": "ETB",
                                                                       "ttl_seconds": 60})).json()
    secret = link["url"].split("#", 1)[1]
    PaymentLink.objects.update(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    r = client.post(f"/v1/links/{link['id']}/claim", headers=bob.h, json={"secret": secret})
    assert r.status_code == 410 and r.json()["error"]["code"] == "LINK_EXPIRED"
    assert balance(client, alice, "ETB") == 1_000
    assert balance(client, bob, "ETB") == 0


def test_sweep_and_cancel(client: Api, alice: TestUser) -> None:
    fund(client, alice, "ETB", 1_000)
    l1 = (client.post("/v1/links", headers=alice.idem(), json={"amount": 100, "currency": "ETB"})).json()
    l2 = (client.post("/v1/links", headers=alice.idem(), json={"amount": 200, "currency": "ETB"})).json()
    assert (client.post(f"/v1/links/{l1['id']}/cancel", headers=alice.h)).json()["status"] == "cancelled"
    n = deeplinks.sweep_expired(now=datetime.now(UTC) + timedelta(days=1))
    assert n == 1
    assert (client.get(f"/v1/links/{l2['id']}")).json()["status"] == "expired"
    assert balance(client, alice, "ETB") == 1_000
