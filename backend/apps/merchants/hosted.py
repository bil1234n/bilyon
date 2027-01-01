"""Hosted checkout page (`/checkout/<payment id>`): what a merchant's customer sees in a browser, with every way to pay.

On a computer the Bilyon choice shows a QR code (deep link `bilyon://checkout/<id>`) and can send a request to a phone;
on a phone it opens the app. telebirr, M-PESA and cards are handled by apps/methods. The page asks the public status
endpoint how it's going and returns to the merchant's `return_url` when it's paid. No card data, no cookies, no
third-party scripts. English and Amharic.

A shop can show this page inside its own (static `bilyon/checkout.js`), but only from websites it listed: anybody else's
page gets a blank frame.
"""
from __future__ import annotations

import io
import uuid
from typing import Any
from urllib.parse import quote

import segno
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_GET

from apps.core.errors import NotFound
from apps.core.pagetext import pick
from apps.merchants import services
from apps.merchants.models import Payment

_FOR_SCRIPT = ("go", "look_phone", "look_phone_more", "asking", "asking_more", "away", "away_more", "again", "card", "paid",
               "paid_more", "back", "held", "held_more", "expired", "failed", "cancelled", "expires", "network", "wrong",
               "bad_phone", "sent")


def public_out(p: Payment) -> dict[str, Any]:
    """What anybody with the link may know about a payment."""
    from apps.methods import catalog
    from apps.methods import services as methods

    a = p.attempts.first()
    back = f"{p.return_url}{'&' if '?' in p.return_url else '?'}tx_ref={quote(p.tx_ref)}&status={p.status.lower()}"
    return {"id": str(p.id), "livemode": p.livemode, "status": p.status.lower(), "amount": p.amount, "currency": p.currency,
            "capture": p.capture, "title": p.title, "merchant": services.merchant_public(p.merchant), "ref_id": p.ref_id,
            "expires_at": p.expires_at.isoformat(), "deep_link": f"bilyon://checkout/{p.id}",
            "return_url": back if p.return_url else None, "methods": catalog.offered(p),
            "attempt": methods.out(a) if a else None}


def qr(text: str) -> str:
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="svg", border=0, xmldecl=False, svgns=True, omitsize=True, dark="#10271E",
                                     light=None)
    return buf.getvalue().decode()


@xframe_options_exempt
@require_GET
def checkout_page(request: HttpRequest, payment_id: uuid.UUID) -> HttpResponse:
    lang, t = pick(request)
    try:
        p = services.get_public(payment_id)
    except NotFound:
        r = render(request, "merchants/checkout.html", {"missing": True, "t": t, "lang": lang}, status=404)
        r["X-Frame-Options"] = "DENY"
        return r
    shop = p.merchant
    words = {k: v.replace("{shop}", shop.name) for k, v in t.items()}
    parent = request.GET.get("parent", "")
    embed = request.GET.get("embed") == "1"
    parent = parent if embed and parent in shop.allowed_origins else ""
    first = public_out(p)
    resp = render(request, "merchants/checkout.html", {
        "p": p, "lang": lang, "t": t, "qr_svg": qr(first["deep_link"]), "deep_link": first["deep_link"],
        "keep": f"embed=1&parent={quote(parent)}&" if parent else "",
        "words": {"pay_to": words["pay_to"], "over_more": words["over_more"],
                  "go_telebirr": t["go"].replace("{method}", "telebirr")},
        "page": {"id": str(p.id), "status": first["status"], "expires_at": first["expires_at"], "first": first,
                 "parent": parent, "words": {k: words[k] for k in _FOR_SCRIPT}}})
    if parent:
        resp.frame_ancestors = parent  # type: ignore[attr-defined]  # read by SecurityHeadersMiddleware
    else:
        resp["X-Frame-Options"] = "DENY"
    resp["Referrer-Policy"] = "no-referrer"
    return resp


@require_GET
def embed_script(request: HttpRequest) -> HttpResponse:
    """/js/checkout.js: one address that never changes, whatever the static files are called."""
    from django.contrib.staticfiles import finders

    path = finders.find("bilyon/checkout.js")
    with open(str(path), encoding="utf-8") as f:
        r = HttpResponse(f.read(), content_type="text/javascript; charset=utf-8")
    r["Cache-Control"] = "public, max-age=3600"
    r["Cross-Origin-Resource-Policy"] = "cross-origin"
    r["Access-Control-Allow-Origin"] = "*"
    return r
