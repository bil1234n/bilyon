"""Template helpers for the dashboard: money in minor units, status pills, relative times."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from django import template
from django.utils import timezone
from django.utils.html import format_html

from apps.core.currency import MINOR_UNITS

register = template.Library()

_TONES = {"succeeded": "ok", "paid": "ok", "active": "ok", "approved": "ok", "pending": "warn", "open": "warn",
          "draft": "muted", "trialing": "info", "past_due": "bad", "failed": "bad", "declined": "bad",
          "rejected": "bad", "cancelled": "muted", "canceled": "muted", "expired": "muted", "void": "muted",
          "overdue": "bad", "uncollectible": "bad", "review": "warn", "open_case": "warn", "closed": "muted",
          "block": "bad", "flag": "warn", "frozen": "bad", "suspended": "bad", "inactive": "muted", "archived": "muted",
          "refunded": "muted", "needs_response": "warn", "under_review": "info", "won": "ok", "lost": "bad",
          "withdrawn": "muted", "owner": "info", "in_transit": "info", "returned": "bad",
          "default": "info", "redeemed": "ok", "authorized": "info", "ready": "warn", "checking": "info", "sending": "info",
          "done": "ok", "sent": "info", "queued": "info", "problem": "bad", "invited": "warn", "same": "ok", "close": "warn",
          "different": "bad", "verified": "ok"}
_WORDS = {"succeeded": "paid", "pending": "waiting", "authorized": "to charge", "ready": "needs approval",
          "sent": "on its way", "queued": "on its way", "same": "name matches", "close": "name is close",
          "different": "name is different", "needs_response": "answer it"}


@register.filter
def money(amount: Any, currency: str = "ETB") -> str:
    """12345, "ETB" -> "123.45 ETB" (integer minor units, no float rounding)."""
    try:
        n = int(amount or 0)
    except (TypeError, ValueError):
        return "—"
    exp = MINOR_UNITS.get(currency, 2)
    neg, n = n < 0, abs(n)
    whole, frac = divmod(n, 10**exp) if exp else (n, 0)
    body = f"{whole:,}" + (f".{frac:0{exp}d}" if exp else "")
    return f"{'-' if neg else ''}{body} {currency}"


@register.filter
def br(amount: Any, currency: str = "ETB") -> str:
    """12345 -> "Br 123.45", the way the app and the customer pages write it."""
    s = money(amount, currency)
    return f"Br {s.removesuffix(' ETB')}" if s.endswith(" ETB") else s


@register.filter
def bigmoney(amount: Any, currency: str = "ETB") -> str:
    """The large amount on a payment page: a small "Br" and small cents around the number."""
    exp = MINOR_UNITS.get(currency, 2)
    whole, frac = divmod(int(amount or 0), 10**exp) if exp else (int(amount or 0), 0)
    return format_html('<span class="br">{}</span>{}<span class="ct">{}</span>', "Br" if currency == "ETB" else currency,
                       f"{whole:,}", f".{frac:0{exp}d}" if exp else "")


@register.filter
def pill(status: Any) -> str:
    s = str(status or "").lower()
    return format_html('<span class="pill pill-{}">{}</span>', _TONES.get(s, "muted"), _WORDS.get(s, s.replace("_", " ")))


@register.filter
def method_name(code: str) -> str:
    from apps.dashboard.views import METHOD_NAMES

    return METHOD_NAMES.get(code, code)


@register.filter
def channel_name(code: str) -> str:
    from apps.dashboard.views import CHANNELS

    return CHANNELS.get(code, code)


@register.filter
def words(code: str) -> str:
    """not_charged_in_time -> Not charged in time"""
    return str(code or "").replace("_", " ").capitalize()


@register.filter
def ago(value: Any) -> str:
    if not value:
        return "—"
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    secs = int((timezone.now() - value).total_seconds())
    if secs < 60:
        return "just now"
    for unit, size in (("d", 86400), ("h", 3600), ("min", 60)):
        if secs >= size:
            return f"{secs // size} {unit} ago"
    return "just now"


@register.filter
def percent(bps: Any) -> str:
    return f"{int(bps or 0) / 100:g}%"


@register.filter
def as_json(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True)


@register.filter
def get_item(d: Any, key: Any) -> Any:
    """dict lookup by (stringified) key, or list lookup by index."""
    if isinstance(d, (list, tuple)):
        try:
            return d[int(key)]
        except (ValueError, IndexError, TypeError):
            return None
    return (d or {}).get(str(key), (d or {}).get(key))


_EVENTS = {"LOGIN": "Signed in", "STEP_UP": "Confirmed an action", "PIN_FAILED": "Wrong PIN entered",
           "PIN_LOCKED": "PIN locked after wrong tries", "PIN_RESET": "PIN reset by SMS", "PIN_CHANGED": "PIN changed",
           "DEVICE_TRUSTED": "Phone added", "DEVICE_UNTRUSTED": "Phone removed", "SESSION_REVOKED": "Signed out",
           "BIOMETRICS_ON": "Fingerprint or face turned on", "BIOMETRICS_OFF": "Fingerprint or face turned off",
           "ACCOUNT_FROZEN": "Account frozen", "ACCOUNT_UNFROZEN": "Account unfrozen",
           "WEB_LOGIN_APPROVED": "Browser sign-in approved from the app", "TWO_FACTOR_ON": "Two-step sign-in on",
           "TWO_FACTOR_OFF": "Two-step sign-in off", "OFFLINE_LOADED": "Loaded offline money"}


@register.filter
def humankind(kind: Any) -> str:
    return _EVENTS.get(str(kind), str(kind).replace("_", " ").capitalize())
