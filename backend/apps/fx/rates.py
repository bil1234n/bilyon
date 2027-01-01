"""Mid-market rate providers."""
from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from decimal import Decimal, getcontext

import httpx
from django.conf import settings

from apps.core.errors import BilyonError

getcontext().prec = 40
RATE_Q = Decimal("0.000000000001")


class RateProvider(ABC):
    @abstractmethod
    def usd_rates(self) -> dict[str, Decimal]:
        """Units of each currency per 1 USD."""

    def mid_rate(self, sell: str, buy: str) -> Decimal:
        rates = self.usd_rates()
        if sell not in rates or buy not in rates:
            raise BilyonError(f"There's no exchange rate for {sell} to {buy} right now", code="FX_RATE_UNAVAILABLE",
                              status_code=503)
        return (rates[buy] / rates[sell]).quantize(RATE_Q)


class StaticRateProvider(RateProvider):
    def __init__(self, rates: dict[str, object]) -> None:
        self._rates = {k.upper(): Decimal(str(v)) for k, v in rates.items()}

    def usd_rates(self) -> dict[str, Decimal]:
        return self._rates


class HttpRateProvider(RateProvider):
    """Pulls {"base": "USD", "rates": {...}} from a feed, cached `ttl` seconds. If the feed fails, the last good rates
    serve for `max_age` seconds, then the static table does (in production that one is empty: old rates cost money, so
    exchange stops instead). Thread-safe for multi-threaded WSGI/ASGI workers."""

    def __init__(self, url: str, fallback: RateProvider, ttl: float = 15.0, max_age: float = 900.0) -> None:
        self.url, self.fallback, self.ttl, self.max_age = url, fallback, ttl, max_age
        self._cache: tuple[float, dict[str, Decimal]] | None = None
        self._lock = threading.Lock()

    def usd_rates(self) -> dict[str, Decimal]:
        now = time.monotonic()
        cached = self._cache
        if cached and now - cached[0] < self.ttl:
            return cached[1]
        with self._lock:
            try:
                data = httpx.get(self.url, timeout=2.0).raise_for_status().json()
                if data.get("base", "USD") != "USD":
                    raise ValueError("feed base must be USD")
                rates = {k.upper(): Decimal(str(v)) for k, v in data["rates"].items()}
                rates["USD"] = Decimal(1)
                self._cache = (now, rates)
                return rates
            except Exception:  # noqa: BLE001
                fresh_enough = self._cache and now - self._cache[0] < self.max_age
                return self._cache[1] if self._cache and fresh_enough else self.fallback.usd_rates()


_provider: RateProvider | None = None


def get_rate_provider() -> RateProvider:
    global _provider
    if _provider is None:
        static = StaticRateProvider(settings.BILYON["FX_RATES"])
        url = settings.BILYON["FX_RATES_URL"]
        _provider = HttpRateProvider(url, static) if url else static
    return _provider


def set_rate_provider(p: RateProvider | None) -> None:
    global _provider
    _provider = p
