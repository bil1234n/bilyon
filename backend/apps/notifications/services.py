"""In-app notification inbox (and optional SMS receipts), fed by the same live events the app receives.

`from_event` is called by the event publisher after COMMIT for every user event; the events worth keeping become
inbox items, so a user who was offline still sees what happened. Users who turned on SMS receipts also get a text
for money received and bills paid.
"""

from __future__ import annotations

import uuid
from typing import Any

from apps.core.currency import MINOR_UNITS


def _money(amount: Any, currency: Any) -> str:
    exp = MINOR_UNITS.get(str(currency), 2)
    try:
        v = int(amount) / 10**exp
    except (TypeError, ValueError):
        return ""
    return f"{abs(v):,.{exp}f} {'birr' if currency == 'ETB' else currency}"


_ALERTS = {
    "PIN_LOCKED": "PIN locked after wrong tries",
    "PIN_RESET": "PIN changed by SMS",
    "DEVICE_TRUSTED": "Opened on a new phone",
    "PASSKEY_REMOVED": "A passkey was removed",
    "WEB_LOGIN_APPROVED": "Signed in on a computer",
    "GUEST_PAY_USED": "Paid on another phone",
    "BIOMETRICS_ON": "Fingerprint or face turned on",
    "DEVICE_FROZEN": "Phone blocked from paying offline",
}


def _render(name: str, d: dict[str, Any]) -> tuple[str, str] | None:
    if (
        name == "transaction.posted"
        and int(d.get("amount", 0) or 0) > 0
        and d.get("account_kind") == "USER_WALLET"
        and d.get("kind") not in ("DEPOSIT", "FX_EXCHANGE", "OFFLINE_RELEASE", "LINK_REFUND", "MERCHANT_REFUND",
                                  "BULK_PAYOUT_PAID", "PAYMENT_HOLD_RELEASED", "MERCHANT_PAYOUT", "TOP_UP",
                                  "BANK_TRANSFER_RETURNED")
    ):
        who = (d.get("counterparty") or {}).get("display_name") if isinstance(d.get("counterparty"), dict) else None
        return f"You received {_money(d['amount'], d.get('currency'))}", f"From {who}" if who else ""
    if name == "request.received":
        who = d.get("name") or d.get("from")
        return f"{who} asked you for {_money(d.get('amount'), d.get('currency'))}", str(d.get("memo") or "")
    if name == "request.reminder":
        return (f"{d.get('from')} is still waiting for {_money(d.get('amount'), d.get('currency'))}",
                str(d.get("memo") or ""))
    if name == "payment.prompt":
        return f"{d.get('merchant')} is asking you to pay", _money(d.get("amount"), d.get("currency"))
    if name == "refund.received":
        return f"Refund of {_money(d.get('amount'), d.get('currency'))}", f"From {d.get('merchant')}"
    if name == "invoice.received":
        return (
            f"New invoice from {d.get('merchant')}",
            f"{_money(d.get('amount'), d.get('currency'))}, number {d.get('number')}",
        )
    if name == "subscription.payment_failed":
        return f"Couldn't renew your {d.get('merchant')} subscription", str(d.get("reason") or "")
    if name == "bill.paid":
        body = f"Receipt {d.get('receipt_no')}" + (f". Token {d['token']}" if d.get("token") else "")
        return f"You paid {d.get('biller')} {_money(d.get('amount'), 'ETB')}", body
    if name == "bill.pending":
        return (
            f"{d.get('biller')} payment is processing",
            f"{_money(d.get('amount'), 'ETB')} is on hold until {d.get('biller')} confirms. "
            "If it doesn't go through, it comes back to you automatically.",
        )
    if name == "bill.refunded":
        return f"Refunded: {_money(d.get('amount'), 'ETB')} from {d.get('biller')}", str(d.get("reason") or "")
    if name == "dispute.created":
        return (
            f"Dispute opened: {_money(d.get('amount'), d.get('currency'))}",
            f"{d.get('customer')} disputed a payment ({d.get('reason_label')}). Respond by {d.get('respond_by')}.",
        )
    if name == "dispute.updated":
        return f"Your dispute with {d.get('merchant')} was updated", str(d.get("message") or "")
    if name == "dispute.resolved":
        won = d.get("outcome") == "customer"
        return (
            ("Dispute decided in your favour" if d.get("audience") == "customer" else "Dispute lost")
            if won
            else ("Dispute closed" if d.get("audience") == "customer" else "Dispute won"),
            f"{_money(d.get('amount'), d.get('currency'))}. {d.get('note') or ''}".strip(),
        )
    if name == "payout.returned":
        return (f"Payout {d.get('number')} came back", f"{_money(d.get('amount'), d.get('currency'))} is back in your "
                f"business balance. {d.get('reason') or ''}".strip())
    if name == "payout.received":
        return f"{d.get('merchant')} paid you {_money(d.get('amount'), d.get('currency'))}", str(d.get("note") or "")
    if name == "payment.charged":
        rest = int(d.get("returned") or 0)
        return (f"{d.get('merchant')} charged {_money(d.get('amount'), d.get('currency'))}",
                f"{_money(rest, d.get('currency'))} that was set aside is back in your wallet." if rest else
                "From the money you set aside for them.")
    if name == "payment.released":
        return (f"{d.get('merchant')} didn't charge you",
                f"{_money(d.get('amount'), d.get('currency'))} is back in your wallet.")
    if name == "refund.failed":
        return (f"A refund of {_money(d.get('amount'), d.get('currency'))} didn't go through",
                f"{d.get('reason') or 'The customer could not be paid back'}. The money is back in your business balance.")
    if name == "bulk_payout.ready":
        return (f"{d.get('title')} is waiting for you",
                f"{d.get('count')} people, {_money(d.get('amount'), d.get('currency'))}. Check the names and approve it.")
    if name == "bulk_payout.done":
        failed = int(d.get("failed") or 0)
        return (f"{d.get('title')} is paid out", f"{d.get('paid')} paid" + (f", {failed} came back." if failed else "."))
    if name == "partner.invited":
        share = f"{d['percent']:g}%" if d.get("percent") is not None else _money(d.get("amount"), d.get("currency"))
        return (f"{d.get('merchant')} wants to share sales with you",
                f"{d.get('business')} would get {share} of each. Refunds take the same share back. Answer in the dashboard.")
    if name == "partner.answered":
        return (f"{d.get('business')} {'accepted' if d.get('accepted') else 'said no to'} your partnership", "")
    if name == "cashout.completed":
        return (f"You took out {_money(d.get('amount'), d.get('currency'))} in cash",
                f"At agent {d.get('agent')} ({d.get('agent_code')}). Fee {_money(d.get('fee'), d.get('currency'))}.")
    if name == "wallet.topped_up":
        return f"You added {_money(d.get('amount'), d.get('currency'))}", f"From {d.get('method_name')}."
    if name == "bank_transfer.paid":
        return (f"{d.get('name')} got {_money(d.get('amount'), d.get('currency'))}", f"{d.get('bank')} confirmed it.")
    if name == "bank_transfer.returned":
        return (f"{_money(d.get('amount'), d.get('currency'))} came back from {d.get('bank')}",
                f"{d.get('reason') or 'The bank sent it back'}. It's in your wallet again, fee included.")
    if name == "cashin.completed":
        return (f"You put in {_money(d.get('amount'), d.get('currency'))} in cash",
                f"At agent {d.get('agent')} ({d.get('agent_code')}).")
    if name == "team.invited":
        return f"You were added to {d.get('merchant')}", f"Role: {d.get('role')}. Sign in at the Bilyon dashboard."
    if name == "kyc.updated":
        return (
            "Verification approved" if d.get("status") == "approved" else "Verification not approved",
            f"You're now level {d.get('level')}" if d.get("status") == "approved" else str(d.get("reason") or ""),
        )
    if name == "business.checked":
        ok = d.get("status") == "approved"
        return (f"{d.get('merchant')} is checked" if ok else f"{d.get('merchant')} wasn't approved yet",
                "Customers now see a green tick next to your name." if ok else str(d.get("reason") or ""))
    if name == "merchant.payment_received":
        return f"{d.get('customer')} paid {_money(d.get('amount'), d.get('currency'))}", str(d.get("title") or "")
    if name == "invoice.paid":
        return f"Invoice {d.get('number')} was paid", _money(d.get("amount"), d.get("currency"))
    if name == "security.event" and d.get("kind") == "PAYOUT_ACCOUNT_ADDED":
        return "New payout account added", f"{d.get('detail')}. If you don't recognise this, remove it now."
    if name == "security.event" and d.get("kind") in _ALERTS:
        return _ALERTS[d["kind"]], "Wasn't you? Freeze your wallet now under Profile, Security."
    return None


def from_event(user_id: Any, name: str, data: dict[str, Any]) -> None:
    from apps.accounts.models import User
    from apps.events.publisher import publish
    from apps.notifications.models import Notification

    r = _render(name, data)
    if r is None:
        return
    title, body = r
    n = Notification.objects.create(user_id=user_id, kind=name, title=title[:120], body=body[:300], data=data)
    publish(user_id, "notification.created", {"id": str(n.id), "title": n.title, "body": n.body}, notify=False)
    if name in ("transaction.posted", "bill.paid", "bill.refunded", "refund.received", "payout.received", "cashout.completed",
                "cashin.completed") or (name == "security.event" and data.get("kind") == "PAYOUT_ACCOUNT_ADDED"):
        u = User.objects.filter(id=user_id).values("phone", "sms_receipts").first()
        if u and u["sms_receipts"] and u["phone"]:
            from apps.accounts import phone as phone_svc

            phone_svc.send_sms(u["phone"], f"Bilyon: {title}. {body}".strip()[:300])


def out(n: Any) -> dict[str, Any]:
    return {
        "id": str(n.id),
        "kind": n.kind,
        "title": n.title,
        "body": n.body,
        "data": n.data,
        "read": n.read_at is not None,
        "created_at": n.created_at.isoformat(),
    }


def mark_read(user: Any, ids: list[uuid.UUID] | None) -> int:
    from django.utils import timezone

    from apps.notifications.models import Notification

    q = Notification.objects.filter(user=user, read_at__isnull=True)
    if ids:
        q = q.filter(id__in=ids)
    return q.update(read_at=timezone.now())
