"""Bank and mobile-money transfer rails (EthSwitch-style or a bank partner's API), for payouts, salaries and people
sending from their wallet.

`resolve` returns the account holder's name (shown before the account is saved, like telebirr's "confirm name").
`send` has two outcomes: raises `RailDeclined` (definitely not sent: the payout is rolled back) or returns
(accepted or unknown: the payout is IN_TRANSIT and `status(reference)` is polled until "paid" or "returned").
The reference is the payout number; rails must treat it as an idempotency key.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from django.conf import settings

from apps.core.errors import BilyonError, NotFound


@dataclass(frozen=True)
class Bank:
    code: str
    name: str
    kind: str  # "bank" | "wallet"
    pattern: str  # account number regex (after removing spaces/dashes)
    label: str = "Account number"


BANKS: dict[str, Bank] = {
    b.code: b
    for b in [
        Bank("cbe", "Commercial Bank of Ethiopia", "bank", r"1000\d{9}"),
        Bank("awash", "Awash Bank", "bank", r"\d{13,14}"),
        Bank("dashen", "Dashen Bank", "bank", r"\d{13}"),
        Bank("boa", "Bank of Abyssinia", "bank", r"\d{8,16}"),
        Bank("coop", "Cooperative Bank of Oromia", "bank", r"\d{13}"),
        Bank("telebirr", "telebirr", "wallet", r"09\d{8}|07\d{8}", "Phone number"),
        Bank("mpesa", "M-PESA", "wallet", r"07\d{8}", "Phone number"),
    ]
}


class RailDeclined(BilyonError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="PAYOUT_DECLINED", status_code=502)


class Rail(Protocol):
    name: str

    def resolve(self, bank: Bank, account: str) -> str: ...

    def send(self, bank: Bank, account: str, name: str, amount: int, currency: str, reference: str) -> None: ...

    def status(self, reference: str) -> dict[str, Any]:
        """{"state": "paid"} | {"state": "returned", "reason": str} | {"state": "in_transit"}"""
        ...


class SandboxRail:
    """Accounts ending 0000 don't exist; ending 9999 are accepted, then returned ("account closed")."""

    name = "sandbox"
    _NAMES = ["Kaleb Assefa", "Hiwot Tadesse", "Biruk Alemu", "Tigist Haile", "Samuel Bekele"]

    def __init__(self) -> None:
        self._sent: dict[str, str] = {}

    def resolve(self, bank: Bank, account: str) -> str:
        if account.endswith("0000"):
            raise NotFound(f"No {bank.name} account with that number", code="BANK_ACCOUNT_NOT_FOUND")
        h = int(hashlib.sha256(f"{bank.code}{account}".encode()).hexdigest(), 16)
        return self._NAMES[h % len(self._NAMES)]

    def send(self, bank: Bank, account: str, name: str, amount: int, currency: str, reference: str) -> None:
        self._sent[reference] = account

    def status(self, reference: str) -> dict[str, Any]:
        account = self._sent.get(reference, "")
        if account.endswith("9999"):
            return {"state": "returned", "reason": "The bank returned it: account closed"}
        return {"state": "paid"}


class HttpRail:
    """POST /v1/accounts/resolve {bank, account} -> {name}; POST /v1/transfers {...reference} -> 200/202 | 4xx;
    GET /v1/transfers/{reference} -> {state}. Bearer key + HMAC-SHA256 over "<timestamp>.<body>"."""

    name = "http"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        secret: str,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not (base_url and api_key and secret):
            raise RuntimeError("BILYON_PAYOUT_API_URL, BILYON_PAYOUT_API_KEY and BILYON_PAYOUT_API_SECRET are required")
        self._c = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)
        self._key, self._secret = api_key, secret.encode()

    def _h(self, body: bytes) -> dict[str, str]:
        ts = str(int(time.time()))
        return {
            "Authorization": f"Bearer {self._key}",
            "X-Timestamp": ts,
            "Content-Type": "application/json",
            "X-Signature": hmac.new(self._secret, ts.encode() + b"." + body, hashlib.sha256).hexdigest(),
        }

    def _post(self, path: str, payload: dict[str, Any]) -> httpx.Response:
        body = json.dumps(payload, separators=(",", ":")).encode()
        return self._c.post(path, content=body, headers=self._h(body))

    def resolve(self, bank: Bank, account: str) -> str:
        try:
            r = self._post("/v1/accounts/resolve", {"bank": bank.code, "account": account})
        except httpx.HTTPError as exc:
            raise BilyonError(
                f"{bank.name} can't be reached right now", code="BANK_UNAVAILABLE", status_code=502
            ) from exc
        if r.status_code == 404:
            raise NotFound(f"No {bank.name} account with that number", code="BANK_ACCOUNT_NOT_FOUND")
        if r.status_code != 200 or not r.json().get("name"):
            raise BilyonError(f"{bank.name} can't be reached right now", code="BANK_UNAVAILABLE", status_code=502)
        return str(r.json()["name"])[:120]

    def send(self, bank: Bank, account: str, name: str, amount: int, currency: str, reference: str) -> None:
        payload = {
            "bank": bank.code,
            "account": account,
            "name": name,
            "amount": amount,
            "currency": currency,
            "reference": reference,
        }
        try:
            r = self._post("/v1/transfers", payload)
        except httpx.ConnectError as exc:
            raise RailDeclined(f"{bank.name} can't be reached. Nothing was sent.") from exc
        except httpx.HTTPError:
            return  # unknown: treated as in transit and reconciled by reference
        if 400 <= r.status_code < 500 and r.status_code not in (408, 409, 429):
            try:
                msg = str(r.json().get("message") or "")
            except ValueError:
                msg = ""
            raise RailDeclined(msg or f"{bank.name} declined the transfer")

    def status(self, reference: str) -> dict[str, Any]:
        path = f"/v1/transfers/{reference}"
        try:
            r = self._c.get(path, headers=self._h(path.encode()))
        except httpx.HTTPError:
            return {"state": "in_transit"}
        if r.status_code == 404:
            return {"state": "returned", "reason": "The bank never received it"}
        if r.status_code != 200:
            return {"state": "in_transit"}
        d = r.json()
        st = str(d.get("state", "")).lower()
        if st == "paid":
            return {"state": "paid"}
        if st in ("returned", "failed"):
            return {"state": "returned", "reason": str(d.get("reason") or "Returned by the bank")[:200]}
        return {"state": "in_transit"}


class NoRail:
    """No bank connection. Nothing is promised and nothing is taken."""

    name = "off"

    def resolve(self, bank: Bank, account: str) -> str:
        raise BilyonError("Sending to banks isn't available yet", code="BANKS_OFF", status_code=503)

    def send(self, bank: Bank, account: str, name: str, amount: int, currency: str, reference: str) -> None:
        raise RailDeclined("Sending to banks isn't available yet")

    def status(self, reference: str) -> dict[str, Any]:
        return {"state": "in_transit"}


def from_settings() -> Rail:
    c = settings.BILYON
    if c.get("PAYOUT_PROVIDER") == "off":
        return NoRail()
    if c.get("PAYOUT_PROVIDER") == "http":
        return HttpRail(c["PAYOUT_API_URL"], c["PAYOUT_API_KEY"], c["PAYOUT_API_SECRET"])
    return SandboxRail()
