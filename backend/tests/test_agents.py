"""Agent network: cash in with commission, cash-out codes (PIN, hold, one-time code, 5-strike lock, expiry,
cancel), fee split, suspension, and the ledger staying balanced throughout."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.agents import services
from apps.agents.models import Withdrawal
from apps.ledger import reconcile
from tests.conftest import Api, TestUser, balance, fund, step_up


def with_pin(client: Api, u: TestUser, path: str, body: dict[str, Any], key: str) -> Any:
    r = client.post(path, body, headers=u.idem(key))
    if r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED":
        tok = step_up(client, u, r.json()["error"]["detail"]["intent"])
        r = client.post(path, body, headers={**u.idem(key), "X-Step-Up-Token": tok})
    return r


@pytest.fixture
def agent(client: Api, carol: TestUser) -> TestUser:
    u = User.objects.get(id=carol.id)
    u.phone, u.kyc_level = "+251911550001", 1
    u.save()
    staff = User.objects.create(handle="opsag", display_name="Ops", is_staff=True)
    a = services.create_agent(staff, "0911550001", "Bole Mobile Shop", "Bole")
    assert len(a.code) == 7
    fund(client, carol, "ETB", 1_000_000)
    r = client.post("/v1/agent/float", {"amount": 800_000}, headers=carol.idem("float-0001"))
    assert r.status_code == 201 and r.json()["float"] == 800_000
    return carol


def phone_of(u: TestUser, number: str) -> str:
    User.objects.filter(id=u.id).update(phone=number)
    return number


def test_cash_in_moves_float_and_pays_commission(client: Api, agent: TestUser, alice: TestUser) -> None:
    ph = phone_of(alice, "+251911550002")
    r = with_pin(client, agent, "/v1/agent/cashin", {"phone": "0911550002", "amount": 200_000}, "cashin-0001")
    assert r.status_code == 201, r.text
    assert r.json()["commission"] == 1_000  # 0.5 %
    again = with_pin(client, agent, "/v1/agent/cashin", {"phone": "0911550002", "amount": 200_000}, "cashin-0001")
    assert again.json()["id"] == r.json()["id"]
    assert balance(client, alice, "ETB") == 200_000
    me = client.get("/v1/agent/me", headers=agent.h).json()
    assert me["float"] == 600_000 and me["today"]["cash_in"] == 200_000 and me["commission_total"] == 1_000
    assert balance(client, agent, "ETB") == 200_000 + 1_000
    hist = client.get("/v1/transactions", headers=alice.h).json()["items"][0]
    assert hist["kind"] == "CASH_IN" and hist["counterparty"]["display_name"] == "Agent Bole Mobile Shop"
    assert client.get("/v1/agent/me", headers=alice.h).json()["error"]["code"] == "NOT_AN_AGENT"
    assert ph and reconcile.run()["ok"]


def test_cash_out_code_redeemed_once_with_fee_split(client: Api, agent: TestUser, alice: TestUser) -> None:
    phone_of(alice, "+251911550003")
    fund(client, alice, "ETB", 300_000)
    r = with_pin(client, alice, "/v1/cashout", {"amount": 100_000}, "cashout-0001")
    assert r.status_code == 201, r.text
    w = r.json()
    assert w["fee"] == 1_000 and len(w["code"]) == 6 and w["status"] == "active"
    assert balance(client, alice, "ETB") == 300_000 - 101_000
    replay = with_pin(client, alice, "/v1/cashout", {"amount": 100_000}, "cashout-0001").json()
    assert replay["id"] == w["id"] and replay["code"] is None  # the code is never stored or shown twice
    assert (
        with_pin(client, alice, "/v1/cashout", {"amount": 50_000}, "cashout-0002").json()["error"]["code"]
        == "WITHDRAWAL_ACTIVE"
    )
    wrong = client.post(
        "/v1/agent/cashout",
        {"phone": "0911550003", "code": "000000" if w["code"] != "000000" else "111111"},
        headers=agent.h,
    )
    assert wrong.json()["error"]["code"] == "WRONG_CODE"
    ok = client.post("/v1/agent/cashout", {"phone": "0911550003", "code": w["code"]}, headers=agent.h).json()
    assert ok["status"] == "redeemed" and ok["give_cash"] == 100_000 and ok["customer"] == "Alice"
    assert (
        client.post("/v1/agent/cashout", {"phone": "0911550003", "code": w["code"]}, headers=agent.h).json()["error"][
            "code"
        ]
        == "NO_ACTIVE_WITHDRAWAL"
    )
    me = client.get("/v1/agent/me", headers=agent.h).json()
    assert me["float"] == 900_000 and me["commission_total"] == 600  # 60 % of the 10 ETB fee
    assert reconcile.run()["ok"]


def test_five_wrong_codes_lock_and_refund(client: Api, agent: TestUser, alice: TestUser) -> None:
    phone_of(alice, "+251911550004")
    fund(client, alice, "ETB", 100_000)
    w = with_pin(client, alice, "/v1/cashout", {"amount": 50_000}, "cashout-0003").json()
    wrong = "123456" if w["code"] != "123456" else "654321"
    codes = [
        client.post("/v1/agent/cashout", {"phone": "0911550004", "code": wrong}, headers=agent.h).json()["error"][
            "code"
        ]
        for _ in range(5)
    ]
    assert codes == ["WRONG_CODE"] * 4 + ["WITHDRAWAL_LOCKED"]
    assert Withdrawal.objects.get(id=w["id"]).status == "CANCELLED"
    assert balance(client, alice, "ETB") == 100_000
    assert (
        client.post("/v1/agent/cashout", {"phone": "0911550004", "code": w["code"]}, headers=agent.h).json()["error"][
            "code"
        ]
        == "NO_ACTIVE_WITHDRAWAL"
    )


def test_expiry_cancel_suspension_and_validation(client: Api, agent: TestUser, alice: TestUser) -> None:
    phone_of(alice, "+251911550005")
    fund(client, alice, "ETB", 100_000)
    assert (
        with_pin(client, alice, "/v1/cashout", {"amount": 500}, "cashout-0004").json()["error"]["code"]
        == "AMOUNT_TOO_SMALL"
    )
    assert (
        with_pin(client, alice, "/v1/cashout", {"amount": 10_050}, "cashout-0005").json()["error"]["code"]
        == "AMOUNT_NOT_WHOLE"
    )
    w = with_pin(client, alice, "/v1/cashout", {"amount": 20_000}, "cashout-0006").json()
    assert client.post(f"/v1/cashout/{w['id']}/cancel", headers=alice.h).json()["status"] == "cancelled"
    assert balance(client, alice, "ETB") == 100_000
    w2 = with_pin(client, alice, "/v1/cashout", {"amount": 20_000}, "cashout-0007").json()
    Withdrawal.objects.filter(id=w2["id"]).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert (
        client.post("/v1/agent/cashout", {"phone": "0911550005", "code": w2["code"]}, headers=agent.h).json()["error"][
            "code"
        ]
        == "NO_ACTIVE_WITHDRAWAL"
    )
    assert services.expire_due() == 1 and balance(client, alice, "ETB") == 100_000
    staff = User.objects.get(handle="opsag")
    services.set_status(staff, User.objects.get(id=agent.id).agent.id, active=False)
    assert client.get("/v1/agent/me", headers=agent.h).json()["error"]["code"] == "AGENT_SUSPENDED"
    no_kyc = User.objects.create(handle="nokyc", display_name="N", phone="+251911550009")
    with pytest.raises(Exception):
        services.create_agent(staff, "0911550009", "Shop")
    assert no_kyc and reconcile.run()["ok"]


def test_ops_agents_page_creates_and_lists(client: Api, alice: TestUser) -> None:
    from django.test import Client

    from tests.test_compliance import _ops_login, staff

    User.objects.filter(id=alice.id).update(phone="+251911550010", kyc_level=1)
    staff("opsag2", "+251911990021")
    c = Client()
    _ops_login(c, "0911990021")
    r = c.post(
        "/ops/agents",
        {"action": "create", "phone": "0911550010", "name": "Piassa Kiosk", "location": "Piassa"},
        follow=True,
    )
    assert b"Agent created" in r.content and b"Piassa Kiosk" in r.content
    assert c.get("/ops/ledger").status_code == 200
