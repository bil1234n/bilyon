"""Puts the API reference in chapters a developer recognises, businesses first."""
from __future__ import annotations

from typing import Any

BUSINESS = [
    ("Take payments", "Create a payment, send the customer to its page or to their phone, and check that it was paid.",
     ("/v1/checkout", "/v1/payments", "/v1/refunds", "/v1/customers", "/v1/partners")),
    ("Links, invoices and subscriptions", "Get paid without writing a checkout.",
     ("/v1/payment_links", "/v1/invoices", "/v1/plans", "/v1/subscriptions", "/v1/billing")),
    ("Payouts", "Move your balance to a bank, or pay many people at once.",
     ("/v1/payouts", "/v1/bulk-payouts", "/v1/banks", "/v1/bank_accounts")),
    ("Disputes", "Answer customers who say something went wrong.", ("/v1/disputes",)),
    ("Your business", "Profile, keys, webhooks, logs and team.",
     ("/v1/merchants", "/v1/businesses", "/v1/events")),
    ("Checkout page", "What the hosted page itself calls. No key needed.", ("/v1/public",)),
]
APP = [
    ("App: sign-in and security", "", ("/v1/auth", "/v1/me", "/v1/devices", "/v1/security", "/v1/kyc", "/v1/realtime", "/v1/web",
                                       "/v1/time")),
    ("App: pay and get paid", "", ("/v1/pay", "/v1/transfers", "/v1/requests", "/v1/split", "/v1/links", "/v1/users",
                                   "/v1/gestures", "/v1/fx", "/v1/miniapps", "/v1/social", "/v1/payment")),
    ("App: paying without internet", "", ("/v1/offline", "/v1/touch")),
    ("App: paying on another phone", "", ("/v1/guest",)),
    ("App: bills, cash and statements", "", ("/v1/bill", "/v1/cash", "/v1/agent", "/v1/withdraw", "/v1/statements",
                                             "/v1/transactions", "/v1/balances", "/v1/notifications", "/v1/sandbox")),
]


def chapters(result: dict[str, Any], generator: Any, request: Any, public: bool) -> dict[str, Any]:
    everything = BUSINESS + APP
    # the longest matching beginning wins, so /v1/payment_links isn't filed under /v1/payment
    prefixes = sorted(((p, name) for name, _, ps in everything for p in ps), key=lambda x: -len(x[0]))
    for path in [p for p in result["paths"] if not p.startswith("/v1/")]:
        del result["paths"][path]
    for path, verbs in result["paths"].items():
        name = next((n for p, n in prefixes if path.startswith(p)), "App: other")
        for op in verbs.values():
            if isinstance(op, dict):
                op["tags"] = [name]
    result["tags"] = [{"name": n, "description": d} for n, d, _ in everything]
    return result
