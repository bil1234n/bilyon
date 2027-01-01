"""Filling your own wallet from telebirr, M-PESA or a card, and sending money out to a bank account."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.conf import settings
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.bills import services as bills
from apps.fx import rates
from apps.ledger import reconcile
from apps.methods import services as methods
from apps.methods.connectors.base import Found, Refunded
from apps.methods.connectors.sandbox import Sandbox
from apps.methods.models import PaymentAttempt
from apps.notifications.models import Notification
from apps.settlements import rails, transfers
from apps.settlements import services as settlements
from apps.settlements.models import BankTransfer
from tests.conftest import Api, TestUser, balance, fund, step_up


def add(client: Api, u: TestUser, amount: int, method: str = "telebirr", key: str = "topup-key-1", **more: Any) -> Any:
    return client.post("/v1/me/top-ups", {"method": method, "amount": amount, **more}, headers=u.idem(key))


def look(client: Api, u: TestUser, pk: str) -> dict:
    PaymentAttempt.objects.filter(id=pk, status="WAITING").update(next_check_at=timezone.now() - timedelta(seconds=1))
    return client.get(f"/v1/me/top-ups/{pk}", headers=u.h).json()


# --- in -----------------------------------------------------------------------------------------------------------
def test_adding_money_from_telebirr(client: Api, alice: TestUser, bob: TestUser) -> None:
    before = balance(client, alice, "ETB")
    ways = client.get("/v1/me/top-ups", headers=alice.h).json()
    assert [w["code"] for w in ways["ways"]] == ["telebirr", "mpesa", "card"] and ways["left_today"] == 1_000_000
    r = add(client, alice, 50_000).json()
    assert (r["status"], r["amount"], r["fee"], r["total"]) == ("waiting", 50_000, 0, 50_000)
    assert add(client, alice, 50_000).json()["id"] == r["id"]  # the app asked twice: still one top-up
    assert add(client, alice, 60_000).json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert look(client, alice, r["id"])["status"] == "waiting" and balance(client, alice, "ETB") == before
    assert client.get(f"/v1/me/top-ups/{r['id']}", headers=bob.h).status_code == 404
    web = Client()
    assert b"Asking telebirr" in web.get(f"/pay/done/{r['id']}").content
    page = web.get(f"/pay/sandbox/{r['id']}")
    assert b"Add money to your wallet" in page.content
    back = web.post(f"/pay/sandbox/{r['id']}", {"outcome": "pay"}, follow=True)
    assert back.redirect_chain[-1][0] == f"/pay/done/{r['id']}" and b"In your wallet" in back.content
    done = look(client, alice, r["id"])
    assert done["status"] == "paid" and balance(client, alice, "ETB") == before + 50_000
    row = next(i for i in client.get("/v1/transactions", headers=alice.h).json()["items"] if i["kind"] == "TOP_UP")
    assert row["counterparty"]["display_name"] == "telebirr" and row["entry_id"] == done["entry_id"]
    assert Notification.objects.filter(user_id=alice.id, kind="wallet.topped_up").get().title == "You added 500.00 birr"
    assert reconcile.run()["ok"]


def test_mpesa_asks_your_own_phone_unless_you_say_otherwise(client: Api, alice: TestUser) -> None:
    assert add(client, alice, 10_000, "mpesa").json()["error"]["code"] in ("WRONG_NETWORK", "INVALID_PHONE")
    User.objects.filter(id=alice.id).update(phone="+251711000009")
    r = add(client, alice, 10_000, "mpesa", "topup-key-2").json()
    assert r["action"] == {"type": "phone", "phone": "0711...09"}
    PaymentAttempt.objects.update(created_at=timezone.now() - timedelta(seconds=10))
    assert look(client, alice, r["id"])["status"] == "paid"
    poor = add(client, alice, 10_000, "mpesa", "topup-key-3", phone_number="0711000012").json()
    PaymentAttempt.objects.filter(id=poor["id"]).update(created_at=timezone.now() - timedelta(seconds=10))
    d = look(client, alice, poor["id"])
    assert d["status"] == "failed" and "enough money" in d["reason"]


def test_cards_need_a_checked_id_and_cost_a_fee(client: Api, alice: TestUser) -> None:
    assert client.get("/v1/me/top-ups", headers=alice.h).json()["ways"][2]["locked"]
    assert add(client, alice, 100_000, "card").json()["error"]["code"] == "KYC_REQUIRED"
    User.objects.filter(id=alice.id).update(kyc_level=1)
    before = balance(client, alice, "ETB")
    r = add(client, alice, 101_000, "card", "topup-key-2").json()
    assert (r["amount"], r["fee"], r["total"]) == (101_000, 2_600, 103_600)  # 25.25 birr, rounded up to a whole one
    methods.choose_sandbox_outcome(r["id"], "pay")
    assert balance(client, alice, "ETB") == before + 101_000
    assert reconcile.run()["ok"]


def test_limits_and_whole_birr(client: Api, alice: TestUser) -> None:
    for amount in (900, 10_050, 0):
        assert add(client, alice, amount).status_code in (400, 422)
    over = add(client, alice, 500_100).json()["error"]
    assert over["code"] == "LIMIT_EXCEEDED" and over["detail"] == {"max": 500_000, "can_upgrade": True}
    add(client, alice, 500_000, key="topup-key-2")
    add(client, alice, 450_000, key="topup-key-3")
    assert add(client, alice, 60_000, key="topup-key-4").json()["error"]["detail"]["max"] == 50_000
    User.objects.filter(id=alice.id).update(frozen_at=timezone.now())
    assert add(client, alice, 1_000, key="topup-key-5").json()["error"]["code"] == "ACCOUNT_FROZEN"


def test_a_wrong_amount_is_never_credited(client: Api, alice: TestUser, monkeypatch: Any) -> None:
    before = balance(client, alice, "ETB")
    r = add(client, alice, 50_000).json()
    sent_back: list[int] = []
    monkeypatch.setattr(Sandbox, "look_up", lambda self, a: Found("paid", 5_000, "ETB", "X", "someone"))
    monkeypatch.setattr(Sandbox, "refund", lambda self, a, amount, *_: sent_back.append(amount) or Refunded("done", "R"))
    d = look(client, alice, r["id"])
    assert d["status"] == "returned" and sent_back == [5_000] and balance(client, alice, "ETB") == before
    assert b"goes back" in Client().get(f"/pay/done/{r['id']}").content


# --- out ----------------------------------------------------------------------------------------------------------
@pytest.fixture
def bank() -> Any:
    r = rails.SandboxRail()
    settlements.set_rail(r)
    yield r
    settlements.set_rail(None)


def find(client: Api, u: TestUser, account: str, code: str = "cbe") -> dict:
    return client.post("/v1/bank-transfers/lookup", {"bank": code, "account_number": account}, headers=u.h).json()


def send(client: Api, u: TestUser, who: dict, amount: int, key: str = "transfer-1", **more: Any) -> Any:
    body = {"bank": who["bank"], "account_number": who["account_number"], "account_name": who["account_name"],
            "amount": amount, **more}
    r = client.post("/v1/bank-transfers", body, headers=u.idem(key))
    if r.status_code == 401:
        tok = step_up(client, u, r.json()["error"]["detail"]["intent"])
        r = client.post("/v1/bank-transfers", body, headers={**u.idem(key), "X-Step-Up-Token": tok})
    return r


def test_sending_to_a_bank_account(client: Api, alice: TestUser, bank: Any) -> None:
    fund(client, alice, "ETB", 100_000)
    before = balance(client, alice, "ETB")
    who = find(client, alice, "1000 1234 56789")
    assert who["bank_name"] == "Commercial Bank of Ethiopia" and who["fee"] == 500 and who["account_name"]
    body = {"bank": "cbe", "account_number": who["account_number"], "account_name": who["account_name"], "amount": 2_000}
    small = client.post("/v1/bank-transfers", body, headers=alice.idem("small-one"))
    assert small.status_code == 401  # it can't be called back, so it is confirmed whatever the amount
    t = send(client, alice, who, 40_000, note="Rent").json()
    assert (t["status"], t["amount"], t["fee"], t["account_last4"]) == ("on_the_way", 40_000, 500, "6789")
    assert balance(client, alice, "ETB") == before - 40_500
    again = send(client, alice, who, 40_000, note="Rent").json()
    assert again["id"] == t["id"] and balance(client, alice, "ETB") == before - 40_500
    assert reconcile.run()["ok"]
    transfers.sweep(min_age_seconds=0)
    assert client.get(f"/v1/bank-transfers/{t['id']}", headers=alice.h).json()["status"] == "paid"
    assert Notification.objects.filter(user_id=alice.id, kind="bank_transfer.paid").exists()
    page = client.get("/v1/bank-transfers", headers=alice.h).json()
    assert page["recent"][0]["account_name"] == who["account_name"] and len(page["items"]) == 1
    row = client.get("/v1/transactions", headers=alice.h).json()["items"][0]
    assert row["kind"] == "BANK_TRANSFER" and row["counterparty"]["display_name"] == who["account_name"]
    assert reconcile.run()["ok"]


def test_a_transfer_that_comes_back_returns_the_fee_too(client: Api, alice: TestUser, bank: Any) -> None:
    fund(client, alice, "ETB", 100_000)
    before = balance(client, alice, "ETB")
    t = send(client, alice, find(client, alice, "1000123459999"), 30_000).json()
    transfers.sweep(min_age_seconds=0)
    d = client.get(f"/v1/bank-transfers/{t['id']}", headers=alice.h).json()
    assert d["status"] == "returned" and "account closed" in d["reason"]
    assert balance(client, alice, "ETB") == before and reconcile.run()["ok"]


def test_refused_at_once_and_a_crash_before_the_bank_heard(client: Api, alice: TestUser, bank: Any, monkeypatch: Any) -> None:
    fund(client, alice, "ETB", 100_000)
    before, who = balance(client, alice, "ETB"), find(client, alice, "1000123456789")
    with monkeypatch.context() as m:
        def no(*_a: Any) -> None:
            raise rails.RailDeclined("CBE is closed today")
        m.setattr(bank, "send", no)
        r = send(client, alice, who, 30_000).json()
        assert r["status"] == "returned" and r["reason"] == "CBE is closed today" and balance(client, alice, "ETB") == before
    with monkeypatch.context() as m:
        m.setattr(transfers, "hand_over", lambda pk: None)  # the server stopped right after the commit
        r = send(client, alice, who, 30_000, "transfer-2").json()
    assert BankTransfer.objects.get(id=r["id"]).status == "QUEUED" and reconcile.run()["ok"]
    transfers.sweep(min_age_seconds=0)
    transfers.sweep(min_age_seconds=0)
    assert BankTransfer.objects.get(id=r["id"]).status == "PAID" and reconcile.run()["ok"]


def test_the_name_must_still_be_the_one_you_saw(client: Api, alice: TestUser, bank: Any) -> None:
    fund(client, alice, "ETB", 100_000)
    before, who = balance(client, alice, "ETB"), find(client, alice, "1000123456789")
    r = send(client, alice, {**who, "account_name": "Somebody Else"}, 30_000)
    assert r.json()["error"]["code"] == "NAME_CHANGED" and balance(client, alice, "ETB") == before
    User.objects.filter(id=alice.id).update(pin_reset_at=timezone.now())
    assert send(client, alice, who, 30_000, "transfer-2").json()["error"]["code"] == "COOLING_OFF"


# --- not set up -----------------------------------------------------------------------------------------------------
def test_services_that_are_off_take_nothing(client: Api, alice: TestUser, monkeypatch: Any) -> None:
    fund(client, alice, "ETB", 100_000)
    for name in ("PAYOUT_PROVIDER", "BILLS_PROVIDER"):
        monkeypatch.setitem(settings.BILYON, name, "off")
    monkeypatch.setitem(settings.BILYON, "METHODS", {"telebirr": "off", "mpesa": "off", "card": "off"})
    settlements.set_rail(None)
    bills.set_adapter(None)
    try:
        assert find(client, alice, "1000123456789")["error"]["code"] == "BANKS_OFF"
        assert client.get("/v1/billers", headers=alice.h).json()["items"] == []
        r = client.post("/v1/bills/lookup", {"biller": "aawsa", "account_number": "12345678"}, headers=alice.h)
        assert r.json()["error"]["code"] == "BILLS_OFF"
        assert client.get("/v1/me/top-ups", headers=alice.h).json()["ways"] == []
        assert add(client, alice, 10_000).json()["error"]["code"] == "METHOD_NOT_OFFERED"
    finally:
        settlements.set_rail(None)
        bills.set_adapter(None)


def test_old_exchange_rates_are_not_used(monkeypatch: Any) -> None:
    feed = rates.HttpRateProvider("https://rates.example/usd", rates.StaticRateProvider({"ETB": 1}), ttl=0, max_age=900)

    class Answer:
        def raise_for_status(self) -> Any:
            return self

        def json(self) -> dict:
            return {"base": "USD", "rates": {"ETB": "150"}}

    monkeypatch.setattr(rates.httpx, "get", lambda *_a, **_k: Answer())
    assert feed.mid_rate("USD", "ETB") == 150

    def down(*_a: Any, **_k: Any) -> Any:
        raise OSError("no route")

    monkeypatch.setattr(rates.httpx, "get", down)
    assert feed.mid_rate("USD", "ETB") == 150  # a short outage
    feed._cache = (feed._cache[0] - 901, feed._cache[1])  # type: ignore[index]
    with pytest.raises(rates.BilyonError):
        feed.mid_rate("USD", "ETB")
