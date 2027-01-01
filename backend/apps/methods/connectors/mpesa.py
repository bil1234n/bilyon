"""M-PESA Ethiopia (Safaricom): a payment request on the customer's own phone, confirmed with their M-PESA PIN.

Their developer kit has no way to ask how a request ended, only a callback. So the callback address is a secret made for
this one attempt, and the answer has to name the same request we sent. Refunds go to the payer's M-PESA number over the
payout connection.
"""
from __future__ import annotations

import base64
import threading
import time
from typing import TYPE_CHECKING, Any

import httpx
from django.utils import timezone

from apps.methods.connectors.base import WAITING, Declined, Found, Refunded, Started, Unavailable, answer, mask, minor

if TYPE_CHECKING:
    from apps.methods.models import PaymentAttempt

_REASONS = {"1": "There wasn't enough money in the M-PESA account.", "1032": "The payment was cancelled on the phone.",
            "1037": "The phone didn't answer in time.", "2001": "The M-PESA PIN was wrong."}


class Mpesa:
    def __init__(self, cfg: dict[str, str], transport: httpx.BaseTransport | None = None) -> None:
        need = ("API_URL", "CONSUMER_KEY", "CONSUMER_SECRET", "SHORT_CODE", "PASS_KEY")
        if missing := [k for k in need if not cfg.get(k)]:
            raise RuntimeError("M-PESA needs " + ", ".join(f"MPESA_{k}" for k in missing))
        self.cfg = cfg
        self._http = httpx.Client(base_url=cfg["API_URL"].rstrip("/"), timeout=20, transport=transport)
        self._token, self._token_until, self._lock = "", 0.0, threading.Lock()

    def _bearer(self) -> str:
        with self._lock:
            if time.time() < self._token_until:
                return self._token
            try:
                r = self._http.get("/v1/token/generate", params={"grant_type": "client_credentials"},
                                   auth=(self.cfg["CONSUMER_KEY"], self.cfg["CONSUMER_SECRET"]))
            except httpx.HTTPError as exc:
                raise Unavailable("M-PESA isn't answering right now. Try another way to pay.") from exc
            d = answer(r, "M-PESA")
            if not d.get("access_token"):
                raise Unavailable("M-PESA isn't answering right now. Try another way to pay.")
            self._token = str(d["access_token"])
            self._token_until = time.time() + max(60, int(d.get("expires_in") or 3600) - 120)
            return self._token

    def start(self, a: PaymentAttempt, back_url: str, callback_url: str) -> Started:
        stamp = timezone.localtime().strftime("%Y%m%d%H%M%S")
        code, phone = self.cfg["SHORT_CODE"], a.phone.lstrip("+")
        password = base64.b64encode(f"{code}{self.cfg['PASS_KEY']}{stamp}".encode()).decode()
        action = {"type": "phone", "phone": mask(a.phone)}
        try:
            r = self._http.post("/mpesa/stkpush/v3/processrequest", headers={"Authorization": f"Bearer {self._bearer()}"},
                                json={"MerchantRequestID": a.reference, "BusinessShortCode": code, "Password": password,
                                      "Timestamp": stamp, "TransactionType": "CustomerPayBillOnline",
                                      "Amount": a.amount // 100, "PartyA": phone, "PartyB": code, "PhoneNumber": phone,
                                      "CallBackURL": callback_url, "AccountReference": a.shown_ref,
                                      "TransactionDesc": a.payee[:60], "ReferenceData": []})
        except httpx.ConnectError as exc:
            raise Unavailable("M-PESA isn't answering right now. Try another way to pay.") from exc
        except httpx.HTTPError:
            return Started(action)  # it may well have reached the phone: wait for the callback
        d = answer(r, "M-PESA")
        if str(d.get("ResponseCode")) != "0":
            raise Declined("M-PESA couldn't send a request to that number. Check it, or pay another way.")
        return Started(action, str(d.get("CheckoutRequestID") or ""), {"request": str(d.get("MerchantRequestID") or "")})

    def look_up(self, a: PaymentAttempt) -> Found:
        return WAITING

    def read_callback(self, a: PaymentAttempt, body: dict[str, Any]) -> Found:
        cb = ((body.get("Envelope") or body).get("Body") or {}).get("stkCallback") or {}
        if cb.get("MerchantRequestID") not in (a.reference, a.state.get("request")) \
                or (a.provider_ref and cb.get("CheckoutRequestID") != a.provider_ref):
            return WAITING  # not about this request
        code = str(cb.get("ResultCode"))
        if code != "0":
            return Found("failed", reason=_REASONS.get(code, "M-PESA didn't accept the payment."))
        items = {i.get("Name"): i.get("Value") for i in (cb.get("CallbackMetadata") or {}).get("Item") or []}
        return Found("paid", minor(items.get("Amount")), "ETB", str(items.get("MpesaReceiptNumber") or ""), mask(a.phone))

    def refund(self, a: PaymentAttempt, amount: int, reference: str, reason: str) -> Refunded:
        from apps.settlements import rails
        from apps.settlements import services as settle

        rail, sent = settle.rail(), f"sent:{reference}"
        if not a.state.get(sent):
            a.state[sent] = True
            a.save(update_fields=["state"])
            try:
                rail.send(rails.BANKS["mpesa"], "0" + a.phone[4:], "", amount, a.currency, reference)
            except rails.RailDeclined as exc:
                return Refunded("declined", reason=exc.message)
            return Refunded("waiting")
        state = rail.status(reference)
        if state["state"] == "paid":
            return Refunded("done", reference)
        return Refunded("declined", reason=str(state.get("reason"))) if state["state"] == "returned" else Refunded("waiting")
