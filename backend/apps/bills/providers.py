"""Bill aggregator adapters.

Every adapter answers three calls: `lookup`, `pay` and `status`. `pay` has exactly three outcomes, and the caller
treats them differently:

* returns a result dict            -> the provider accepted the payment (receipt, optional token/units)
* raises `ProviderDeclined`        -> the provider *definitely* did not take it (validation, closed account ...)
                                      -> the debit is rolled back, the customer is never charged
* raises `ProviderPending`         -> we don't know (timeout, 5xx, connection dropped after the request left)
                                      -> the debit stands, the payment is PENDING and `status()` is polled later
                                         with the same reference until the provider gives a final answer.

The reference we send is our journal entry id, and providers must treat it as an idempotency key, so asking
again can never pay twice.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import TYPE_CHECKING, Any, Protocol

import httpx
from django.conf import settings

from apps.core.errors import BilyonError, NotFound

if TYPE_CHECKING:
    from apps.bills.services import Biller


class ProviderDeclined(BilyonError):
    def __init__(self, message: str, code: str = "BILLER_DECLINED") -> None:
        super().__init__(message, code=code, status_code=502)


class ProviderPending(Exception):
    """The provider's answer is unknown; reconcile with `status()` later."""


class BillerAdapter(Protocol):
    name: str

    def lookup(self, biller: Biller, account: str) -> dict[str, Any]: ...

    def pay(self, biller: Biller, account: str, amount: int, reference: str) -> dict[str, Any]: ...

    def status(self, biller: Biller, account: str, reference: str) -> dict[str, Any]:
        """{"state": "succeeded", ...result} | {"state": "failed", "reason": str} | {"state": "pending"}"""
        ...


class SandboxAdapter:
    """Deterministic stand-in for a bill aggregator.

    Test accounts: ending 0000 -> not found; 9999 -> provider declines (not charged);
    8888 -> provider times out, then reconciles as succeeded; 7777 -> times out, then fails (auto refund).
    """

    name = "sandbox"
    _NAMES = ["Abebe Kebede", "Meron Tesfaye", "Dawit Haile", "Hanna Girma", "Yonas Alemu", "Selam Bekele"]

    def _h(self, *parts: str) -> int:
        key = settings.BILYON["SESSION_SECRET"].encode() if settings.BILYON["SESSION_SECRET"] else b"sandbox"
        return int(hmac.new(key, "|".join(parts).encode(), hashlib.sha256).hexdigest(), 16)

    def lookup(self, biller: Biller, account: str) -> dict[str, Any]:
        if account.endswith("0000"):
            raise NotFound(f"{biller.account_label} not found at {biller.name}", code="BILL_ACCOUNT_NOT_FOUND")
        out: dict[str, Any] = {"account_name": self._NAMES[self._h(biller.code, account) % len(self._NAMES)]}
        if biller.kind == "postpaid":
            out["amount_due"] = 5_000 + self._h("due", biller.code, account) % 150_000
            out["due_date"] = "end of this month"
        return out

    def _result(self, biller: Biller, amount: int, reference: str) -> dict[str, Any]:
        out: dict[str, Any] = {"receipt_no": f"{biller.code[:3].upper()}{self._h('r', reference) % 10**10:010d}"}
        if biller.code == "eeu_prepaid":
            token = f"{self._h('t', reference) % 10**20:020d}"
            out["token"] = " ".join(token[i : i + 4] for i in range(0, 20, 4))
            out["units"] = f"{amount / 100 / 2.1:.1f} kWh"
        return out

    def pay(self, biller: Biller, account: str, amount: int, reference: str) -> dict[str, Any]:
        if account.endswith("9999"):
            raise ProviderDeclined(f"{biller.name} is not responding. You were not charged.", "BILLER_UNAVAILABLE")
        if account.endswith(("8888", "7777")):
            raise ProviderPending("sandbox timeout")
        return self._result(biller, amount, reference)

    def status(self, biller: Biller, account: str, reference: str, amount: int = 0) -> dict[str, Any]:
        if account.endswith("7777"):
            return {"state": "failed", "reason": f"{biller.name} rejected the payment"}
        return {"state": "succeeded", **self._result(biller, amount, reference)}


class HttpAggregatorAdapter:
    """A bill aggregator's REST API.

    Requests are JSON with `Authorization: Bearer <key>` and an HMAC-SHA256 signature over
    `<unix timestamp>.<body>` in `X-Signature` (+ `X-Timestamp`), so a leaked key alone can't pay.
        POST /v1/lookup    {"biller", "account"}                       -> 200 {...} | 404
        POST /v1/payments  {"biller", "account", "amount", "reference"} -> 200 {"receipt_no", "token"?, "units"?}
                                                                         | 4xx {"message"} (declined)
        GET  /v1/payments/{reference}                                   -> 200 {"state", ...} | 404 (never received)
    """

    name = "http"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        secret: str,
        timeout: float = 12.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not (base_url and api_key and secret):
            raise RuntimeError("BILYON_BILLS_API_URL, BILYON_BILLS_API_KEY and BILYON_BILLS_API_SECRET are required")
        self._client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)
        self._key, self._secret = api_key, secret.encode()

    def _headers(self, body: bytes) -> dict[str, str]:
        ts = str(int(time.time()))
        sig = hmac.new(self._secret, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
        return {
            "Authorization": f"Bearer {self._key}",
            "X-Timestamp": ts,
            "X-Signature": sig,
            "Content-Type": "application/json",
        }

    def _post(self, path: str, payload: dict[str, Any]) -> httpx.Response:
        body = json.dumps(payload, separators=(",", ":")).encode()
        return self._client.post(path, content=body, headers=self._headers(body))

    @staticmethod
    def _msg(r: httpx.Response, fallback: str) -> str:
        try:
            return str(r.json().get("message") or fallback)[:200]
        except ValueError:
            return fallback

    def lookup(self, biller: Biller, account: str) -> dict[str, Any]:
        try:
            r = self._post("/v1/lookup", {"biller": biller.code, "account": account})
        except httpx.HTTPError as exc:
            raise BilyonError(
                f"{biller.name} can't be reached right now", code="BILLER_UNAVAILABLE", status_code=502
            ) from exc
        if r.status_code == 404:
            raise NotFound(f"{biller.account_label} not found at {biller.name}", code="BILL_ACCOUNT_NOT_FOUND")
        if r.status_code != 200:
            raise BilyonError(
                self._msg(r, f"{biller.name} can't be reached right now"), code="BILLER_UNAVAILABLE", status_code=502
            )
        data = r.json()
        return {k: data[k] for k in ("account_name", "amount_due", "due_date") if k in data}

    def pay(self, biller: Biller, account: str, amount: int, reference: str) -> dict[str, Any]:
        payload = {"biller": biller.code, "account": account, "amount": amount, "reference": reference}
        try:
            r = self._post("/v1/payments", payload)
        except httpx.ConnectError as exc:  # never left this machine: definitely not paid
            raise ProviderDeclined(
                f"{biller.name} can't be reached. You were not charged.", "BILLER_UNAVAILABLE"
            ) from exc
        except httpx.HTTPError as exc:  # timeout / dropped mid-flight: unknown
            raise ProviderPending(str(exc)) from exc
        if r.status_code == 200:
            data = r.json()
            return {k: str(data[k]) for k in ("receipt_no", "token", "units") if data.get(k)}
        if 400 <= r.status_code < 500 and r.status_code not in (408, 409, 429):
            raise ProviderDeclined(self._msg(r, f"{biller.name} declined the payment"))
        raise ProviderPending(f"HTTP {r.status_code}")

    def status(self, biller: Biller, account: str, reference: str, amount: int = 0) -> dict[str, Any]:
        path = f"/v1/payments/{reference}"
        try:
            r = self._client.get(path, headers=self._headers(path.encode()))
        except httpx.HTTPError:
            return {"state": "pending"}
        if r.status_code == 404:  # the provider never received it
            return {"state": "failed", "reason": "Not received by the provider"}
        if r.status_code != 200:
            return {"state": "pending"}
        data = r.json()
        state = str(data.get("state", "pending")).lower()
        if state == "succeeded":
            return {"state": "succeeded", **{k: str(data[k]) for k in ("receipt_no", "token", "units") if data.get(k)}}
        if state == "failed":
            return {"state": "failed", "reason": str(data.get("reason") or "Rejected by the provider")[:200]}
        return {"state": "pending"}


class NoBills:
    name = "off"

    def lookup(self, biller: Biller, account: str) -> dict[str, Any]:
        raise BilyonError("Paying bills isn't available yet", code="BILLS_OFF", status_code=503)

    def pay(self, biller: Biller, account: str, amount: int, reference: str) -> dict[str, Any]:
        raise BilyonError("Paying bills isn't available yet", code="BILLS_OFF", status_code=503)

    def status(self, biller: Biller, account: str, reference: str) -> dict[str, Any]:
        return {"state": "pending"}


def from_settings() -> BillerAdapter:
    cfg = settings.BILYON
    if cfg.get("BILLS_PROVIDER") == "off":
        return NoBills()
    if cfg.get("BILLS_PROVIDER", "sandbox") == "http":
        return HttpAggregatorAdapter(
            cfg["BILLS_API_URL"], cfg["BILLS_API_KEY"], cfg["BILLS_API_SECRET"], cfg["BILLS_TIMEOUT_SECONDS"]
        )
    return SandboxAdapter()
