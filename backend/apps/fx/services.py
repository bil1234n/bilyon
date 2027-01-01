"""Mid-market FX routing with TTL-bound rate locks.

Rounding always protects the locked promise: the fee rounds up to the next minor unit and the bought amount
rounds down. An expired lock is persisted as EXPIRED (in its own transaction) before the request fails.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from django.conf import settings
from django.utils import timezone

from apps.core.currency import to_major, to_minor, validate_currency
from apps.core.errors import BilyonError, Conflict, Gone, NotFound
from apps.fx.models import FxQuote
from apps.fx.rates import get_rate_provider
from apps.ledger import services as ledger
from apps.ledger.models import AccountKind, JournalEntry


@dataclass(frozen=True)
class QuoteMath:
    sell_amount: int
    fee_amount: int
    buy_amount: int


def compute_quote(*, sell: str, buy: str, rate: Decimal, fee_bps: int, sell_amount: int | None = None,
                  buy_amount: int | None = None) -> QuoteMath:
    if (sell_amount is None) == (buy_amount is None):
        raise BilyonError("Provide exactly one of sell_amount or buy_amount", code="FX_BAD_REQUEST")
    fee_frac = Decimal(fee_bps) / Decimal(10_000)
    if sell_amount is not None:
        if sell_amount <= 0:
            raise BilyonError("Amount must be positive", code="INVALID_AMOUNT")
        fee = int((Decimal(sell_amount) * fee_frac).to_integral_value(ROUND_CEILING))
        out = int(to_minor(to_major(sell_amount - fee, sell) * rate, buy).to_integral_value(ROUND_FLOOR))
        if out <= 0:
            raise BilyonError("Amount too small to convert", code="FX_AMOUNT_TOO_SMALL")
        return QuoteMath(sell_amount, fee, out)
    assert buy_amount is not None
    if buy_amount <= 0:
        raise BilyonError("Amount must be positive", code="INVALID_AMOUNT")
    net = int(to_minor(to_major(buy_amount, buy) / rate, sell).to_integral_value(ROUND_CEILING))
    gross = int((Decimal(net) / (1 - fee_frac)).to_integral_value(ROUND_CEILING))
    while True:  # walk forward to the minimal sell amount that delivers the promised buy amount
        fwd = compute_quote(sell=sell, buy=buy, rate=rate, fee_bps=fee_bps, sell_amount=gross)
        if fwd.buy_amount >= buy_amount:
            return QuoteMath(gross, fwd.fee_amount, buy_amount)
        gross += 1


def create_quote(*, user_id: uuid.UUID, sell: str, buy: str, sell_amount: int | None,
                 buy_amount: int | None) -> FxQuote:
    cfg = settings.BILYON
    sell, buy = validate_currency(sell), validate_currency(buy)
    if sell == buy:
        raise BilyonError("Sell and buy currency must differ", code="FX_SAME_CURRENCY")
    rate = get_rate_provider().mid_rate(sell, buy)
    m = compute_quote(sell=sell, buy=buy, rate=rate, fee_bps=cfg["FX_FEE_BPS"], sell_amount=sell_amount,
                      buy_amount=buy_amount)
    return FxQuote.objects.create(
        user_id=user_id, sell_currency=sell, buy_currency=buy, sell_amount=m.sell_amount, buy_amount=m.buy_amount,
        fee_amount=m.fee_amount, mid_rate=rate, fee_bps=cfg["FX_FEE_BPS"],
        expires_at=timezone.now() + timedelta(seconds=cfg["FX_QUOTE_TTL_SECONDS"]))


def expire_if_stale(quote_id: uuid.UUID) -> None:
    """Autocommitted, outside the money transaction, so the EXPIRED status survives the failing request."""
    FxQuote.objects.filter(id=quote_id, status=FxQuote.Status.LOCKED, expires_at__lte=timezone.now()).update(
        status=FxQuote.Status.EXPIRED)


def lock_quote(quote_id: uuid.UUID, user_id: uuid.UUID) -> FxQuote:
    """Row-lock a usable quote. Call `expire_if_stale` first, outside the transaction."""
    q = FxQuote.objects.select_for_update().filter(id=quote_id).first()
    if q is None or q.user_id != user_id:
        raise NotFound("Quote not found", code="FX_QUOTE_NOT_FOUND")
    if q.status == FxQuote.Status.CONSUMED:
        raise Conflict("Quote already used", code="FX_QUOTE_CONSUMED")
    if q.status == FxQuote.Status.EXPIRED or q.expires_at <= timezone.now():
        raise Gone("FX rate lock expired; request a new quote", code="FX_QUOTE_EXPIRED")
    return q


def execute_quote(*, quote: FxQuote, payee_id: uuid.UUID | None, idempotency_key: str) -> JournalEntry:
    """Convert (payee = self) or send cross-currency. Caller holds the quote row lock inside an atomic block."""
    user_id = quote.user_id
    payer_w = ledger.wallet(user_id, quote.sell_currency)
    payee_w = ledger.wallet(payee_id or user_id, quote.buy_currency)
    sell_pool = ledger.system(AccountKind.FX_POOL, quote.sell_currency)
    buy_pool = ledger.system(AccountKind.FX_POOL, quote.buy_currency)
    fee_acct = ledger.system(AccountKind.FEE_REVENUE, quote.sell_currency)
    legs = [
        ledger.Leg(payer_w.id, -quote.sell_amount, quote.sell_currency),
        ledger.Leg(sell_pool.id, quote.sell_amount - quote.fee_amount, quote.sell_currency),
        ledger.Leg(buy_pool.id, -quote.buy_amount, quote.buy_currency),
        ledger.Leg(payee_w.id, quote.buy_amount, quote.buy_currency),
    ]
    if quote.fee_amount:
        legs.append(ledger.Leg(fee_acct.id, quote.fee_amount, quote.sell_currency))
    entry, _ = ledger.post_entry(
        kind="FX_EXCHANGE" if not payee_id or payee_id == user_id else "FX_TRANSFER",
        idempotency_key=f"fx:{idempotency_key}", legs=legs,
        metadata={"quote_id": str(quote.id), "mid_rate": str(quote.mid_rate), "fee_bps": quote.fee_bps},
        limit_payer=user_id if payee_id and payee_id != user_id else None)
    quote.status = FxQuote.Status.CONSUMED
    quote.consumed_entry = entry
    quote.save(update_fields=["status", "consumed_entry"])
    return entry


def quote_out(q: FxQuote) -> dict[str, object]:
    return {"id": str(q.id), "sell_currency": q.sell_currency, "buy_currency": q.buy_currency,
            "sell_amount": q.sell_amount, "buy_amount": q.buy_amount, "fee_amount": q.fee_amount,
            "fee_bps": q.fee_bps, "mid_rate": str(q.mid_rate), "status": q.status,
            "expires_at": q.expires_at.isoformat()}

