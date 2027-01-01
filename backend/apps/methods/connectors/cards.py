"""Visa and Mastercard on the acquiring bank's own page (Mastercard Gateway, "Hosted Checkout").

Card numbers never touch this server: we open a session, the customer types the card on the bank's page and passes the
bank's 3-D Secure check there, and we read the order back. That keeps us in the lightest PCI DSS category.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx
from django.conf import settings

from apps.methods.connectors.base import WAITING, Declined, Found, Refunded, Started, Unavailable, answer, birr, minor

if TYPE_CHECKING:
    from apps.methods.models import PaymentAttempt


class Cards:
    def __init__(self, cfg: dict[str, str], transport: httpx.BaseTransport | None = None) -> None:
        if missing := [k for k in ("GATEWAY_URL", "MERCHANT_ID", "PASSWORD") if not cfg.get(k)]:
            raise RuntimeError("Cards need " + ", ".join(f"CARDS_{k}" for k in missing))
        self.host = cfg["GATEWAY_URL"].rstrip("/")
        mid = quote(cfg["MERCHANT_ID"], safe="")
        self._http = httpx.Client(base_url=f"{self.host}/api/rest/version/{cfg.get('VERSION') or 100}/merchant/{mid}",
                                  auth=(f"merchant.{cfg['MERCHANT_ID']}", cfg["PASSWORD"]), timeout=25, transport=transport)

    def _call(self, verb: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        try:
            r = self._http.request(verb, path, json=body)
        except httpx.HTTPError as exc:
            raise Unavailable("Card payments aren't available right now. Try another way to pay.") from exc
        return r.status_code, answer(r, "The card network")

    def start(self, a: PaymentAttempt, back_url: str, callback_url: str) -> Started:
        code, d = self._call("POST", "/session", {
            "apiOperation": "INITIATE_CHECKOUT",
            "interaction": {"operation": "PURCHASE", "returnUrl": back_url, "timeout": 1800, "timeoutUrl": back_url,
                            "merchant": {"name": a.payee[:40]}},
            "order": {"id": a.reference, "amount": birr(a.amount), "currency": a.currency,
                      "description": a.label[:120]}})
        session = (d.get("session") or {}).get("id")
        if code >= 400 or not session:
            raise Declined("The bank didn't open a card payment. Try another way to pay.")
        return Started({"type": "redirect", "url": f"{settings.BILYON['PUBLIC_URL']}/pay/card/{a.id}"},
                       state={"session": session, "script": f"{self.host}/static/checkout/checkout.min.js"})

    def look_up(self, a: PaymentAttempt) -> Found:
        code, d = self._call("GET", f"/order/{a.reference}")
        if code == 400 or code == 404:
            return WAITING  # nobody has typed a card yet
        if d.get("status") == "CAPTURED" and minor(d.get("totalCapturedAmount")):
            card = ((d.get("sourceOfFunds") or {}).get("provided") or {}).get("card") or {}
            brand = str(card.get("brand") or card.get("scheme") or "Card").capitalize()
            return Found("paid", minor(d["totalCapturedAmount"]), str(d.get("currency") or ""), str(d.get("id") or ""),
                         f"{brand} ending {str(card.get('number') or '')[-4:]}".strip())
        if d.get("status") in ("FAILED", "CANCELLED", "EXPIRED"):
            return Found("failed", reason="The bank didn't accept the card.")
        return WAITING

    def read_callback(self, a: PaymentAttempt, body: dict[str, Any]) -> Found:
        return WAITING  # ask them

    def refund(self, a: PaymentAttempt, amount: int, reference: str, reason: str) -> Refunded:
        path = f"/order/{a.reference}/transaction/{reference}"
        code, d = self._call("GET", path)
        if code >= 400:
            code, d = self._call("PUT", path, {"apiOperation": "REFUND", "transaction": {
                "amount": birr(amount), "currency": a.currency}})
        if d.get("result") == "SUCCESS":
            return Refunded("done", reference)
        if d.get("result") in ("FAILURE", "ERROR"):
            why = (d.get("error") or {}).get("explanation") or (d.get("response") or {}).get("gatewayCode") or ""
            return Refunded("declined", reason=str(why)[:140] or "The bank didn't accept the refund")
        return Refunded("waiting")
