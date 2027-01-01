"""The ways to pay a business besides a Bilyon wallet: what they're called, what they cost, and who runs them here."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.conf import settings

if TYPE_CHECKING:
    from apps.merchants.models import Merchant, Payment


@dataclass(frozen=True)
class Method:
    code: str
    name: str
    needs_phone: bool
    hint: str           # what happens next, for the person paying
    prefixes: str = ""  # the networks whose numbers work


METHODS: dict[str, Method] = {m.code: m for m in [
    Method("telebirr", "telebirr", False, "You'll finish on telebirr's own page"),
    Method("mpesa", "M-PESA", True, "We'll send a request to your phone. Type your M-PESA PIN there", "7"),
    Method("card", "Card", False, "Visa or Mastercard, on your bank's secure page"),
]}
# paid by hand at a till, or already agreed some other way: nothing to choose
_NOT_FOR = {"BUY_GOODS", "TOUCH", "GUEST", "SUBSCRIPTION"}


def mode(code: str) -> str:
    """"live" (real credentials), "sandbox" (pretend, for development) or "off"."""
    return str(settings.BILYON["METHODS"].get(code, "off"))


def fee_bps(code: str, m: Merchant) -> int:
    return m.fee_bps if code == "bilyon" else int(settings.BILYON["METHOD_FEE_BPS"].get(code, m.fee_bps))


def highest_fee_bps() -> int:
    return max((int(settings.BILYON["METHOD_FEE_BPS"].get(c, 0)) for c in METHODS), default=0)


def can_use(p: Payment, code: str) -> bool:
    if p.currency != "ETB" or p.capture == "manual" or p.channel in _NOT_FOR or code in p.merchant.methods_off:
        return False
    if code == "mpesa" and p.amount % 100:
        return False  # M-PESA takes whole birr
    return not p.livemode or mode(code) != "off"


def offered(p: Payment) -> list[dict[str, Any]]:
    return [{"code": m.code, "name": m.name, "needs_phone": m.needs_phone, "hint": m.hint}
            for m in METHODS.values() if p.status == "PENDING" and can_use(p, m.code)]
