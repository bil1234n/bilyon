from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from apps.accounts.models import User
from apps.core.errors import BilyonError
from apps.fx.models import FxQuote
from apps.fx.rates import HttpRateProvider, StaticRateProvider
from apps.fx.services import compute_quote
from tests.conftest import Api, TestUser, balance, confirmed, fund


def test_sell_side_quote_rounds_in_customers_promise() -> None:
    m = compute_quote(sell="USD", buy="KES", rate=Decimal("129.5"), fee_bps=25, sell_amount=10_000)
    assert m.fee_amount == 25                     # 0.25% of $100.00
    assert m.buy_amount == 1_291_762              # floor(99.75 * 129.5 * 100)
    assert m.sell_amount == 10_000


def test_buy_side_quote_delivers_at_least_requested() -> None:
    m = compute_quote(sell="EUR", buy="JPY", rate=Decimal("164.347826086957"), fee_bps=25, buy_amount=10_000)
    assert m.buy_amount == 10_000
    fwd = compute_quote(sell="EUR", buy="JPY", rate=Decimal("164.347826086957"), fee_bps=25,
                        sell_amount=m.sell_amount)
    assert fwd.buy_amount >= 10_000
    less = compute_quote(sell="EUR", buy="JPY", rate=Decimal("164.347826086957"), fee_bps=25,
                         sell_amount=m.sell_amount - 1)
    assert less.buy_amount < 10_000  # and the sell amount is minimal


def test_quote_validation() -> None:
    with pytest.raises(BilyonError):
        compute_quote(sell="USD", buy="EUR", rate=Decimal(1), fee_bps=25)
    with pytest.raises(BilyonError):
        compute_quote(sell="USD", buy="EUR", rate=Decimal(1), fee_bps=25, sell_amount=1, buy_amount=1)
    with pytest.raises(BilyonError, match="too small"):
        compute_quote(sell="JPY", buy="USD", rate=Decimal("0.0066"), fee_bps=25, sell_amount=1)


def test_http_provider_falls_back_when_feed_down() -> None:
    p = HttpRateProvider("http://127.0.0.1:9/never", StaticRateProvider({"USD": 1, "EUR": "0.9"}))
    assert (p.mid_rate("USD", "EUR")) == Decimal("0.9")


def test_exchange_flow_and_double_entry(client: Api, alice: TestUser) -> None:
    fund(client, alice, "USD", 10_000)
    q = (client.post("/v1/fx/quotes", headers=alice.h, json={
        "sell_currency": "USD", "buy_currency": "EUR", "sell_amount": 10_000})).json()
    assert q["status"] == "LOCKED" and q["fee_amount"] == 25
    key = alice.idem("fx-exec-00001")
    path = f"/v1/fx/quotes/{q['id']}/execute"
    r = confirmed(client, alice, path, {}, key)
    assert r.status_code == 200, r.text
    assert balance(client, alice, "USD") == 0
    assert balance(client, alice, "EUR") == q["buy_amount"] == 9177
    # Retrying the same request replays instead of double-converting.
    r2 = confirmed(client, alice, path, {}, key)
    assert r2.status_code == 200 and r2.json()["idempotent_replay"] is True
    # A new key on a consumed quote is a conflict.
    r3 = confirmed(client, alice, path, {})
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "FX_QUOTE_CONSUMED"


def test_expired_lock_is_rejected_and_marked(client: Api, alice: TestUser) -> None:
    fund(client, alice, "USD", 10_000)
    q = (client.post("/v1/fx/quotes", headers=alice.h, json={
        "sell_currency": "USD", "buy_currency": "GBP", "sell_amount": 5_000})).json()
    FxQuote.objects.update(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    r = client.post(f"/v1/fx/quotes/{q['id']}/execute", headers=alice.idem())
    assert r.status_code == 410 and r.json()["error"]["code"] == "FX_QUOTE_EXPIRED"
    assert balance(client, alice, "USD") == 10_000
    assert FxQuote.objects.get(id=q["id"]).status == "EXPIRED"


def test_cross_currency_send(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, alice, "USD", 20_000)
    q = (client.post("/v1/fx/quotes", headers=alice.h, json={
        "sell_currency": "USD", "buy_currency": "KES", "buy_amount": 1_000_000})).json()
    r = confirmed(client, alice, "/v1/transfers", {
        "to_handle": "bob", "amount": 1, "currency": "USD", "quote_id": q["id"]})
    assert r.json()["error"]["code"] == "LIMIT_EXCEEDED"  # about 9,700 birr, whatever the currency
    User.objects.filter(id=alice.id).update(kyc_level=2)
    r = confirmed(client, alice, "/v1/transfers", {
        "to_handle": "bob", "amount": 1, "currency": "USD", "quote_id": q["id"]})
    assert r.status_code == 201, r.text
    assert balance(client, bob, "KES") == 1_000_000
    assert balance(client, alice, "USD") == 20_000 - q["sell_amount"]


def test_quote_amount_cannot_dodge_step_up(client: Api, alice: TestUser, bob: TestUser) -> None:
    fund(client, alice, "USD", 100_000)
    q = (client.post("/v1/fx/quotes", headers=alice.h, json={
        "sell_currency": "USD", "buy_currency": "EUR", "sell_amount": 90_000})).json()
    r = client.post("/v1/transfers", headers=alice.idem(), json={
        "to_handle": "bob", "amount": 1, "currency": "USD", "quote_id": q["id"]})
    assert r.status_code == 401 and r.json()["error"]["code"] == "STEP_UP_REQUIRED"


def test_rates_endpoint(client: Api) -> None:
    r = client.get("/v1/fx/rates", params={"base": "EUR"})
    assert r.json()["rates"]["EUR"].startswith("1.0000")
