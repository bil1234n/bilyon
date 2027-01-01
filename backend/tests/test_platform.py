"""Payment requests, transaction history v2, spending limits, security timeline, device & passkey management,
recent contacts, and the live user event stream."""
from __future__ import annotations

from datetime import timedelta

import pytest
from asgiref.sync import sync_to_async
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.test import override_settings
from django.utils import timezone

from apps.gestures.routing import websocket_urlpatterns
from apps.requests.models import PaymentRequest
from tests.conftest import Api, SoftDevice, TestUser, balance, confirmed, fund, register_user, socket_ticket, step_up
from tests.softauthn import SoftAuthenticator

# ------------------------------------------------------------------ payment requests

def test_request_pay_flow(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, bob, "ETB", 5_000)
    r = client.post("/v1/requests", {"from_handle": "@bob", "amount": 1_250, "currency": "ETB", "memo": "lunch"},
                    headers=alice.h)
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["direction"] == "outgoing" and req["counterparty"]["handle"] == "bob" and req["status"] == "PENDING"

    inbox = client.get("/v1/requests", {"direction": "incoming"}, headers=bob.h).json()["items"]
    assert [i["id"] for i in inbox] == [req["id"]] and inbox[0]["counterparty"]["handle"] == "alice"

    key = bob.idem("pay-request-0001")
    r1 = confirmed(client, bob, f"/v1/requests/{req['id']}/pay", None, headers=key)
    r2 = client.post(f"/v1/requests/{req['id']}/pay", headers=key)
    assert r1.status_code == 200 and r1.json()["status"] == "PAID"
    assert r2.json()["idempotent_replay"] is True
    assert balance(client, alice, "ETB") == 1_250 and balance(client, bob, "ETB") == 3_750
    # Only the payer can pay; a paid request cannot be declined.
    r = client.post(f"/v1/requests/{req['id']}/decline", headers=bob.h)
    assert r.json()["error"]["code"] == "REQUEST_NOT_PENDING"


def test_request_decline_cancel_expire_and_permissions(client: Api, alice: TestUser, bob: TestUser,
                                                       carol: TestUser) -> None:
    mk = lambda: client.post("/v1/requests", {"from_handle": "bob", "amount": 100, "currency": "ETB"},  # noqa: E731
                             headers=alice.h).json()["id"]
    a, b, c = mk(), mk(), mk()
    assert client.post(f"/v1/requests/{a}/decline", headers=alice.h).json()["error"]["code"] == "REQUEST_FORBIDDEN"
    assert client.post(f"/v1/requests/{a}/decline", headers=bob.h).json()["status"] == "DECLINED"
    assert client.post(f"/v1/requests/{b}/cancel", headers=bob.h).json()["error"]["code"] == "REQUEST_FORBIDDEN"
    assert client.post(f"/v1/requests/{b}/cancel", headers=alice.h).json()["status"] == "CANCELLED"
    assert client.post(f"/v1/requests/{c}/pay", headers=carol.idem()).status_code == 404  # not a party
    PaymentRequest.objects.filter(id=c).update(expires_at=timezone.now() - timedelta(seconds=1))
    r = client.post(f"/v1/requests/{c}/pay", headers=bob.idem())
    assert r.status_code == 410 and r.json()["error"]["code"] == "REQUEST_EXPIRED"
    assert client.post("/v1/requests", {"from_handle": "alice", "amount": 1, "currency": "ETB"},
                       headers=alice.h).json()["error"]["code"] == "REQUEST_SELF"


@override_settings(BILYON={**__import__("django.conf").conf.settings.BILYON, "REQUEST_MAX_PENDING": 2})
def test_request_spam_limit(client: Api, alice: TestUser, bob: TestUser) -> None:
    for _ in range(2):
        assert client.post("/v1/requests", {"from_handle": "bob", "amount": 1, "currency": "ETB"},
                           headers=alice.h).status_code == 201
    r = client.post("/v1/requests", {"from_handle": "bob", "amount": 1, "currency": "ETB"}, headers=alice.h)
    assert r.json()["error"]["code"] == "REQUEST_LIMIT"


@pytest.mark.parametrize("amount", [100, 60_000])
def test_requests_are_always_confirmed(client: Api, alice: TestUser, bob: TestUser, amount: int) -> None:
    """Somebody else started this payment, so even one birr needs the payer's PIN, fingerprint or passkey."""
    fund(client, bob, "ETB", 100_000)
    rid = client.post("/v1/requests", {"from_handle": "bob", "amount": amount, "currency": "ETB"},
                      headers=alice.h).json()["id"]
    r = client.post(f"/v1/requests/{rid}/pay", headers=bob.idem())
    assert r.json()["error"]["code"] == "STEP_UP_REQUIRED"
    token = step_up(client, bob, r.json()["error"]["detail"]["intent"])
    assert client.post(f"/v1/requests/{rid}/pay", headers={**bob.idem(), "X-Step-Up-Token": token}
                       ).json()["status"] == "PAID"


# ------------------------------------------------------------------ history v2

def test_history_pagination_filters_and_counterparty(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, alice, "ETB", 10_000)
    for i in range(5):
        client.post("/v1/transfers", {"to_handle": "bob", "amount": 100 + i, "currency": "ETB", "memo": f"m{i}"},
                    headers=alice.idem())
    first = client.get("/v1/transactions", {"limit": 2, "wallet_only": "true"}, headers=alice.h).json()
    assert len(first["items"]) == 2 and first["next_cursor"]
    seen = [i["amount"] for i in first["items"]]
    cursor = first["next_cursor"]
    while cursor:
        page = client.get("/v1/transactions", {"limit": 2, "cursor": cursor, "wallet_only": "true"},
                          headers=alice.h).json()
        seen += [i["amount"] for i in page["items"]]
        cursor = page["next_cursor"]
    assert seen == [-104, -103, -102, -101, -100, 10_000]  # newest first, no gaps or duplicates

    outgoing = client.get("/v1/transactions", {"direction": "out", "kind": "P2P"}, headers=alice.h).json()["items"]
    assert len(outgoing) == 5 and all(i["counterparty"]["handle"] == "bob" for i in outgoing)
    assert outgoing[0]["direction"] == "out" and outgoing[0]["meta"]["memo"] == "m4"

    detail = client.get(f"/v1/transactions/{outgoing[0]['entry_id']}", headers=bob.h).json()
    assert detail["counterparty"]["handle"] == "alice" and detail["legs"] == [
        {"account_kind": "USER_WALLET", "amount": 104, "currency": "ETB"}]
    stranger = register_user(client, "eve")
    assert client.get(f"/v1/transactions/{outgoing[0]['entry_id']}", headers=stranger.h).status_code == 404
    assert client.get("/v1/transactions", {"cursor": "garbage"}, headers=alice.h).json()["error"]["code"] == \
        "INVALID_CURSOR"


def test_recent_contacts(client: Api, alice: TestUser, bob: TestUser, carol: TestUser) -> None:
    fund(client, alice, "ETB", 1_000)
    for to in ("bob", "carol", "bob"):
        client.post("/v1/transfers", {"to_handle": to, "amount": 10, "currency": "ETB"}, headers=alice.idem())
    items = client.get("/v1/contacts/recent", headers=alice.h).json()["items"]
    assert [i["handle"] for i in items] == ["bob", "carol"]


def test_buying_from_a_shop_does_not_introduce_its_owner(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, alice, "ETB", 50_000)
    shop = client.post("/v1/merchants", {"name": "Bob's Bakery", "category": "food"}, headers=bob.h).json()["merchant"]
    paid = confirmed(client, alice, "/v1/pay/merchant", {"short_code": shop["short_code"], "amount": 5_000, "currency": "ETB"})
    assert paid.status_code in (200, 201), paid.text
    for who in (alice, bob):
        assert client.get("/v1/contacts/recent", headers=who.h).json()["items"] == []


# ------------------------------------------------------------------ limits

def test_spending_limits(client: Api, alice: TestUser, bob: TestUser, settings) -> None:  # type: ignore[no-untyped-def]
    settings.BILYON = {**settings.BILYON, "RISK_MAX_SINGLE_MINOR": 5_000, "RISK_DAILY_LIMIT_MINOR": 8_000,
                       "RISK_HOURLY_MAX_PAYMENTS": 3}
    fund(client, alice, "ETB", 100_000)
    r = client.post("/v1/transfers", {"to_handle": "bob", "amount": 5_001, "currency": "ETB"}, headers=alice.idem())
    assert r.status_code == 422 and r.json()["error"]["detail"]["limit"] == "single"
    assert client.post("/v1/transfers", {"to_handle": "bob", "amount": 5_000, "currency": "ETB"},
                       headers=alice.idem()).status_code == 201
    r = client.post("/v1/transfers", {"to_handle": "bob", "amount": 3_001, "currency": "ETB"}, headers=alice.idem())
    assert r.json()["error"]["detail"] == {"limit": "daily", "max": 8_000, "used": 5_000, "currency": "ETB",
                                           "remaining": 3_000, "kyc_level": 0, "can_upgrade": True}
    for _ in range(2):
        client.post("/v1/transfers", {"to_handle": "bob", "amount": 1, "currency": "ETB"}, headers=alice.idem())
    r = client.post("/v1/transfers", {"to_handle": "bob", "amount": 1, "currency": "ETB"}, headers=alice.idem())
    assert r.json()["error"]["detail"]["limit"] == "hourly"
    lim = client.get("/v1/me/limits", headers=alice.h).json()
    assert lim["daily_used"] == 5_002 and lim["daily_remaining"] == 2_998 and lim["hourly_count"] == 3
    # Converting your own money is not "spending".
    q = client.post("/v1/fx/quotes", {"sell_currency": "ETB", "buy_currency": "EUR", "sell_amount": 7_000},
                    headers=alice.h).json()
    assert client.post(f"/v1/fx/quotes/{q['id']}/execute", headers=alice.idem()).status_code == 200


# ------------------------------------------------------------------ security & devices

def test_security_timeline_profile_passkeys_and_devices(client: Api, alice: TestUser) -> None:
    opts = client.post("/v1/auth/login/options", {"handle": "alice"}).json()
    client.post("/v1/auth/login/verify", {"challenge_id": opts["challenge_id"],
                                          "credential": alice.authn.get(opts["public_key"])},
                headers={"User-Agent": "BilyonApp/2.0", "X-Forwarded-For": "41.90.1.2"})
    me = client.c.patch("/v1/me", {"display_name": "Alice K."}, format="json", headers=alice.h).json()
    assert me["user"]["display_name"] == "Alice K."
    dev = SoftDevice()
    d = confirmed(client, alice, "/v1/devices", dev.fields(alice.id, "Pixel 9")).json()
    revoked = client.c.delete(f"/v1/devices/{d['id']}", headers=alice.h).json()
    assert revoked["status"] == "REVOKED"
    r = confirmed(client, alice, "/v1/offline/allowances", {"device_id": d["id"], "currency": "ETB", "amount": 10})
    assert r.json()["error"]["code"] == "DEVICE_NOT_ACTIVE"

    events = client.get("/v1/me/security-events", headers=alice.h).json()["items"]
    assert [e["kind"] for e in events] == ["STEP_UP", "DEVICE_REVOKED", "DEVICE_REGISTERED", "STEP_UP",
                                           "PROFILE_UPDATED", "LOGIN", "REGISTERED"]
    login = events[5]
    # Nothing in front of us is trusted to name the caller, so a typed-in X-Forwarded-For is ignored.
    assert login["ip"] == "127.0.0.1" and login["user_agent"] == "BilyonApp/2.0"

    keys = client.get("/v1/me/passkeys", headers=alice.h).json()["items"]
    assert len(keys) == 1
    r = client.c.delete(f"/v1/me/passkeys/{keys[0]['id']}", headers=alice.h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "LAST_PASSKEY"


def test_device_frozen_by_double_spend_shows_in_timeline(client: Api, alice: TestUser, bob: TestUser,
                                                         carol: TestUser) -> None:
    from apps.core.crypto.tokens import b64u

    fund(client, alice, "ETB", 10_000)
    dev = SoftDevice()
    d = confirmed(client, alice, "/v1/devices", dev.fields(alice.id, "x")).json()
    a = confirmed(client, alice, "/v1/offline/allowances", {"device_id": d["id"], "currency": "ETB",
                                                            "amount": 1_000}).json()
    for user, payee in ((bob, bob), (carol, carol)):
        client.post("/v1/offline/sync", {"bundles": [{"allowance": a["allowance_cose"],
                                                      "token": b64u(dev.mint(a["id"], payee.id, 100, "ETB", seq=1))}]},
                    headers=user.h)
    kinds = [e["kind"] for e in client.get("/v1/me/security-events", headers=alice.h).json()["items"]]
    assert kinds[0] == "DEVICE_FROZEN"


# ------------------------------------------------------------------ live events

APP = URLRouter(websocket_urlpatterns)


@pytest.mark.asyncio
async def test_live_event_stream(client: Api, alice: TestUser, bob: TestUser) -> None:
    ticket = await sync_to_async(socket_ticket)(client, bob)
    comm = WebsocketCommunicator(APP, f"/v1/ws/events?ticket={ticket}")

    async def next_event(timeout: float = 3) -> dict:
        """Skip inbox notifications (also pushed live); assert on the payment events themselves."""
        while True:
            e = await comm.receive_json_from(timeout=timeout)
            if e.get("event") != "notification.created":
                return e

    assert (await comm.connect())[0]
    assert (await comm.receive_json_from())["type"] == "hello"

    await sync_to_async(fund)(client, alice, "ETB", 1_000)
    await sync_to_async(client.post)("/v1/transfers", {"to_handle": "bob", "amount": 250, "currency": "ETB"},
                                     headers=alice.idem())
    got = [await next_event() for _ in range(2)]
    by_name = {e["event"]: e["data"] for e in got}
    assert by_name["balance.updated"]["balance"] == 250
    assert by_name["transaction.posted"] == {**by_name["transaction.posted"], "kind": "P2P", "amount": 250}

    await sync_to_async(client.post)("/v1/requests", {"from_handle": "bob", "amount": 99, "currency": "ETB",
                                                      "memo": "tea"}, headers=alice.h)
    ev = await next_event()
    assert ev["event"] == "request.received" and ev["data"]["from"] == "alice" and ev["data"]["memo"] == "tea"

    # A rolled-back payment publishes nothing (events fire only after COMMIT).
    r = await sync_to_async(client.post)("/v1/transfers", {"to_handle": "alice", "amount": 10_000, "currency": "ETB"},
                                         headers=bob.idem())
    assert r.status_code == 422
    await comm.send_json_to({"type": "ping", "t": 5})
    assert (await next_event()).get("t") == 5  # nothing from the rolled-back payment arrived before the pong
    await comm.disconnect()

    bad = WebsocketCommunicator(APP, "/v1/ws/events?ticket=nope")
    await bad.connect()
    assert (await bad.receive_json_from())["type"] == "error"


def test_second_passkey_can_be_removed(client: Api, alice: TestUser) -> None:
    """A user with two passkeys (e.g. phone + laptop) may remove one."""
    from apps.accounts.models import User, WebAuthnCredential

    extra = SoftAuthenticator()
    WebAuthnCredential.objects.create(user=User.objects.get(id=alice.id), credential_id=extra.credential_id,
                                      public_key=b"x")
    keys = client.get("/v1/me/passkeys", headers=alice.h).json()["items"]
    assert client.c.delete(f"/v1/me/passkeys/{keys[1]['id']}", headers=alice.h).status_code == 204
    assert len(client.get("/v1/me/passkeys", headers=alice.h).json()["items"]) == 1
