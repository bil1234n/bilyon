"""Limits and thresholds are set in the home currency (birr). These helpers express any payment in it at the mid-market
rate, so 100 USD is judged as roughly 12,500 ETB, not as 100 of something."""
from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR

from django.conf import settings

from apps.core.currency import to_major, to_minor
from apps.fx.rates import get_rate_provider


def home_currency() -> str:
    return str(settings.BILYON["HOME_CURRENCY"])


def to_home(amount: int, currency: str | None) -> int:
    """Rounded up: a limit check never under-counts."""
    home = home_currency()
    if not currency or currency.upper() == home:
        return amount
    rate = get_rate_provider().mid_rate(currency.upper(), home)
    return int(to_minor(to_major(amount, currency.upper()) * rate, home).to_integral_value(ROUND_CEILING))


def from_home(amount: int, currency: str) -> int:
    """Rounded down: what we tell someone they may still spend is always allowed."""
    home = home_currency()
    if currency.upper() == home:
        return amount
    rate = get_rate_provider().mid_rate(home, currency.upper())
    return int(to_minor(to_major(amount, home) * rate, currency.upper()).to_integral_value(ROUND_FLOOR))
