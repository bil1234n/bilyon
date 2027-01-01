"""What every provider connection can do, and the answers it gives.

A callback from a provider is only ever a hint to go and ask: we look the order up over our own connection and compare
amount and currency before a payment counts as paid. (M-PESA has no lookup for this yet, so its callback carries a
secret address nobody else knows, and has to match the request it answers.)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

import httpx

from apps.core.errors import BilyonError

if TYPE_CHECKING:
    from apps.methods.models import PaymentAttempt


class Declined(BilyonError):
    """The provider definitely said no: nothing was started and nothing was charged."""

    status_code, code = 422, "METHOD_DECLINED"


class Unavailable(BilyonError):
    status_code, code = 502, "METHOD_UNAVAILABLE"


@dataclass(frozen=True)
class Started:
    action: dict[str, Any]
    provider_ref: str = ""
    state: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Found:
    status: str  # "paid" | "failed" | "waiting"
    amount: int | None = None
    currency: str = ""
    provider_ref: str = ""
    payer: str = ""
    reason: str = ""


@dataclass(frozen=True)
class Refunded:
    status: str  # "done" | "declined" | "waiting"
    reference: str = ""
    reason: str = ""


WAITING = Found("waiting")


class Connector(Protocol):
    def start(self, a: PaymentAttempt, back_url: str, callback_url: str) -> Started: ...

    def look_up(self, a: PaymentAttempt) -> Found: ...

    def read_callback(self, a: PaymentAttempt, body: dict[str, Any]) -> Found:
        """What to make of a callback. Providers that can be asked return WAITING here and are asked instead."""
        ...

    def refund(self, a: PaymentAttempt, amount: int, reference: str, reason: str) -> Refunded:
        """Sending the same `reference` again must not refund twice; it's also how we ask how it went."""
        ...


def birr(minor: int) -> str:
    return f"{minor // 100}.{minor % 100:02d}"


def minor(value: Any) -> int | None:
    from decimal import Decimal, InvalidOperation

    try:
        return int((Decimal(str(value)) * 100).to_integral_exact())
    except (InvalidOperation, ValueError, ArithmeticError):
        return None


def mask(phone: str) -> str:
    """+251911223344 -> 0911...44"""
    local = "0" + phone[4:] if phone.startswith("+251") else phone
    return f"{local[:4]}...{local[-2:]}" if len(local) >= 8 else local


def answer(r: httpx.Response, who: str) -> dict[str, Any]:
    """A provider's JSON answer, or an error in words a customer can use."""
    try:
        d = r.json()
    except ValueError as exc:
        raise Unavailable(f"{who} isn't answering right now. Try another way to pay.") from exc
    if r.status_code >= 500 or not isinstance(d, dict):
        raise Unavailable(f"{who} isn't answering right now. Try another way to pay.")
    return d
