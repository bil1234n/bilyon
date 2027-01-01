"""ISO-4217 subset with minor-unit exponents."""
from __future__ import annotations

from decimal import Decimal

from apps.core.errors import BilyonError

MINOR_UNITS: dict[str, int] = {
    "USD": 2, "EUR": 2, "GBP": 2, "KES": 2, "ETB": 2, "NGN": 2, "INR": 2, "JPY": 0,
}


def validate_currency(code: str) -> str:
    code = code.upper()
    if code not in MINOR_UNITS:
        raise BilyonError(f"Unsupported currency {code}", code="UNSUPPORTED_CURRENCY")
    return code


def to_major(amount_minor: int, currency: str) -> Decimal:
    return Decimal(amount_minor).scaleb(-MINOR_UNITS[currency])


def to_minor(amount_major: Decimal, currency: str) -> Decimal:
    """Returns an unrounded Decimal in minor units; callers choose the rounding direction."""
    return amount_major.scaleb(MINOR_UNITS[currency])
