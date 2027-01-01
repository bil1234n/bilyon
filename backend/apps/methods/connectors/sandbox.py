"""Pretend providers, for development and for every business's test mode. No money moves.

telebirr and cards: a stand-in page (/pay/sandbox/...) with buttons for each outcome. M-PESA: the last digit of the
phone number decides: 2 has no money, 3 says no, anything else pays after a few seconds. A refund that ends in 13 santim
is refused.
"""
from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.utils import timezone

from apps.methods.connectors.base import WAITING, Found, Refunded, Started, mask

if TYPE_CHECKING:
    from apps.methods.models import PaymentAttempt

OUTCOMES = {
    "pay": ("paid", ""),
    "no_money": ("failed", "There wasn't enough money in the account."),
    "cancel": ("failed", "The payment was cancelled."),
}


class Sandbox:
    def __init__(self, method: str) -> None:
        self.method = method

    def start(self, a: PaymentAttempt, back_url: str, callback_url: str) -> Started:
        ref = f"TEST{a.reference}"
        if self.method == "mpesa":
            return Started({"type": "phone", "phone": mask(a.phone)}, ref)
        return Started({"type": "redirect", "url": f"{settings.BILYON['PUBLIC_URL']}/pay/sandbox/{a.id}"}, ref)

    def look_up(self, a: PaymentAttempt) -> Found:
        choice = a.state.get("outcome")
        if self.method == "mpesa" and choice is None:
            if a.created_at > timezone.now() - timedelta(seconds=4):
                return WAITING
            choice = {"2": "no_money", "3": "cancel"}.get(a.phone[-1:], "pay")
        if choice not in OUTCOMES:
            return WAITING
        status, reason = OUTCOMES[choice]
        payer = "Test card ending 0008" if self.method == "card" else mask(a.phone or "+251911000067")
        return Found(status, a.amount, a.currency, f"TEST{a.reference}", payer, reason)

    def read_callback(self, a: PaymentAttempt, body: dict[str, Any]) -> Found:
        return WAITING

    def refund(self, a: PaymentAttempt, amount: int, reference: str, reason: str) -> Refunded:
        if amount % 100 == 13:
            return Refunded("declined", reason="The account can't receive money")
        return Refunded("done", f"TEST{reference}")
