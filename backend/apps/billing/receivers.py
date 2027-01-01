"""Keep links, invoices and subscriptions in step with the merchant payments they create."""

from __future__ import annotations

from typing import Any

from django.db.models import F
from django.dispatch import receiver
from django.utils import timezone

from apps.billing.models import Invoice, PaymentLink
from apps.events.publisher import publish
from apps.merchants import webhooks
from apps.merchants.models import Payment
from apps.merchants.signals import payment_succeeded


@receiver(payment_succeeded)
def on_payment_succeeded(sender: Any, payment: Payment, **_: Any) -> None:
    meta = payment.metadata or {}
    if link_id := meta.get("link_id"):
        PaymentLink.objects.filter(id=link_id).update(
            payments_count=F("payments_count") + 1, total_collected=F("total_collected") + payment.amount
        )
        link = PaymentLink.objects.filter(id=link_id).first()
        if link and link.max_payments is not None and link.payments_count >= link.max_payments:
            PaymentLink.objects.filter(id=link_id).update(active=False)
    if inv_id := meta.get("invoice_id"):
        inv = Invoice.objects.select_for_update().select_related("merchant").filter(id=inv_id).first()
        if inv and inv.status == Invoice.Status.OPEN:
            inv.status, inv.paid_at, inv.payment = Invoice.Status.PAID, timezone.now(), payment
            if payment.customer_id and not inv.customer_id:
                inv.customer_id = payment.customer_id
            inv.save(update_fields=["status", "paid_at", "payment", "customer"])
            from apps.billing.services import invoice_out

            webhooks.emit(inv.merchant, "invoice.paid", invoice_out(inv), livemode=inv.livemode)
            publish(
                inv.merchant.owner_id,
                "invoice.paid",
                {"invoice_id": str(inv.id), "number": inv.number, "amount": inv.total, "currency": inv.currency},
            )
