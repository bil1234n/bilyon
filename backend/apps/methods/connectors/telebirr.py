"""telebirr web checkout (Ethio telecom's H5 / C2B API).

1. a token from the app secret, 2. `payment.preorder` gives a prepay id, 3. the customer goes to telebirr's own page and
types number and PIN there, 4. telebirr calls us back, and we ask `payment.queryorder` what really happened.

Every request is signed: all fields, those of biz_content included, sorted and joined as k=v&k=v, RSA-PSS with SHA-256
and a 32-byte salt. Their servers use port 38443, sometimes with a certificate from their own authority: point
TELEBIRR_CA_FILE at it. Checking certificates can't be turned off here.
"""
from __future__ import annotations

import base64
import secrets
import threading
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from apps.methods.connectors.base import (
    WAITING,
    Declined,
    Found,
    Refunded,
    Started,
    Unavailable,
    answer,
    birr,
    mask,
    minor,
)

if TYPE_CHECKING:
    from apps.methods.models import PaymentAttempt

_UNSIGNED = {"sign", "sign_type", "header", "refund_info", "openType", "raw_request", "biz_content"}
_PAID = {"PAY_SUCCESS", "Completed"}
_FAILED = {"PAY_FAILED": "telebirr didn't accept the payment.", "PAY_CANCEL": "The payment was cancelled.",
           "ORDER_CLOSED": "The telebirr page timed out.", "Failure": "telebirr didn't accept the payment.",
           "Expired": "The telebirr page timed out."}


class Telebirr:
    def __init__(self, cfg: dict[str, str], transport: httpx.BaseTransport | None = None) -> None:
        need = ("API_URL", "WEB_URL", "FABRIC_APP_ID", "APP_SECRET", "APP_ID", "MERCHANT_CODE", "PRIVATE_KEY")
        if missing := [k for k in need if not cfg.get(k)]:
            raise RuntimeError("telebirr needs " + ", ".join(f"TELEBIRR_{k}" for k in missing))
        self.cfg = cfg
        self._key = serialization.load_pem_private_key(cfg["PRIVATE_KEY"].encode(), None)
        self._http = httpx.Client(base_url=cfg["API_URL"].rstrip("/"), timeout=20, transport=transport,
                                  verify=cfg.get("CA_FILE") or True)
        self._token, self._token_until, self._lock = "", 0.0, threading.Lock()

    # --- talking to them ---
    @staticmethod
    def signing_text(req: dict[str, Any]) -> str:
        flat = {k: v for k, v in {**req, **(req.get("biz_content") or {})}.items() if k not in _UNSIGNED}
        return "&".join(f"{k}={flat[k]}" for k in sorted(flat))

    def _sign(self, req: dict[str, Any]) -> str:
        sig = self._key.sign(self.signing_text(req).encode(),  # type: ignore[union-attr,call-arg]
                             padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256())
        return base64.b64encode(sig).decode()

    def _bearer(self) -> str:
        with self._lock:
            if time.time() < self._token_until:
                return self._token
            try:
                r = self._http.post("/payment/v1/token", json={"appSecret": self.cfg["APP_SECRET"]},
                                    headers={"X-APP-Key": self.cfg["FABRIC_APP_ID"]})
            except httpx.HTTPError as exc:
                raise Unavailable("telebirr isn't answering right now. Try another way to pay.") from exc
            token = answer(r, "telebirr").get("token")
            if not token:
                raise Unavailable("telebirr isn't answering right now. Try another way to pay.")
            self._token, self._token_until = str(token), time.time() + 1500
            return self._token

    def _call(self, path: str, method: str, biz: dict[str, Any]) -> dict[str, Any]:
        req: dict[str, Any] = {
            "timestamp": str(int(time.time())), "nonce_str": secrets.token_hex(16), "method": method, "version": "1.0",
            "biz_content": {"appid": self.cfg["APP_ID"], "merch_code": self.cfg["MERCHANT_CODE"], **biz}}
        req["sign"], req["sign_type"] = self._sign(req), "SHA256WithRSA"
        try:
            r = self._http.post(path, json=req, headers={"X-APP-Key": self.cfg["FABRIC_APP_ID"],
                                                         "Authorization": self._bearer()})
        except httpx.HTTPError as exc:
            raise Unavailable("telebirr isn't answering right now. Try another way to pay.") from exc
        if r.status_code == 401:
            self._token_until = 0.0
        return answer(r, "telebirr")

    # --- the connector ---
    def start(self, a: PaymentAttempt, back_url: str, callback_url: str) -> Started:
        d = self._call("/payment/v1/merchant/preOrder", "payment.preorder", {
            "notify_url": callback_url, "redirect_url": back_url, "merch_order_id": a.reference, "trade_type": "Checkout",
            "title": "".join(c if c.isalnum() or c == " " else " " for c in a.payee)[:60].strip(),
            "total_amount": birr(a.amount), "trans_currency": a.currency, "timeout_express": "30m",
            "business_type": "BuyGoods", "payee_identifier": self.cfg["MERCHANT_CODE"], "payee_identifier_type": "04",
            "payee_type": "5000", "callback_info": a.shown_ref})
        prepay = (d.get("biz_content") or {}).get("prepay_id")
        if str(d.get("code")) != "0" or not prepay:
            raise Declined("telebirr didn't accept this payment. Try another way to pay.")
        page = {"appid": self.cfg["APP_ID"], "merch_code": self.cfg["MERCHANT_CODE"], "nonce_str": secrets.token_hex(16),
                "prepay_id": prepay, "timestamp": str(int(time.time()))}
        page |= {"sign": self._sign(page), "sign_type": "SHA256WithRSA"}
        url = f"{self.cfg['WEB_URL'].rstrip('?')}?{urlencode(page)}&version=1.0&trade_type=Checkout"
        return Started({"type": "redirect", "url": url}, state={"prepay_id": prepay})

    def look_up(self, a: PaymentAttempt) -> Found:
        d = self._call("/payment/v1/merchant/queryOrder", "payment.queryorder", {"merch_order_id": a.reference})
        biz = d.get("biz_content") or {}
        state = str(biz.get("order_status") or biz.get("trade_status") or "")
        if state in _PAID:
            who = str(biz.get("msisdn") or biz.get("payer_identifier") or "")
            return Found("paid", minor(biz.get("total_amount")), str(biz.get("trans_currency") or "ETB"),
                         str(biz.get("trans_id") or biz.get("payment_order_id") or ""), mask(who) if who else "telebirr")
        return Found("failed", reason=_FAILED[state]) if state in _FAILED else WAITING

    def read_callback(self, a: PaymentAttempt, body: dict[str, Any]) -> Found:
        return WAITING  # ask them

    def refund(self, a: PaymentAttempt, amount: int, reference: str, reason: str) -> Refunded:
        d = self._call("/payment/v1/merchant/refund", "payment.refund", {
            "merch_order_id": a.reference, "refund_request_no": reference, "refund_reason": reason[:60] or "Refund",
            "refund_amount": birr(amount), "trans_currency": a.currency})
        biz = d.get("biz_content") or {}
        state = str(biz.get("refund_status") or "")
        if state in ("REFUND_SUCCESS", "Success"):
            return Refunded("done", str(biz.get("refund_order_id") or reference))
        if state == "REFUND_FAILED" or (str(d.get("code")) != "0" and not state):
            return Refunded("declined", reason=str(d.get("msg") or "telebirr didn't accept the refund")[:140])
        return Refunded("waiting")
