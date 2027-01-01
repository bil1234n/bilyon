"""Everything that has to happen without anybody asking for it: refund expired payment links, release offline money that
ran out, finish touch payments whose timers were lost, expire unpaid checkouts, look up telebirr / M-PESA / card payments,
follow up bank transfers, renew subscriptions, decide disputes, send webhooks.

Three ways to run it, and they can run side by side because every job claims its rows:
  * `python manage.py bilyon_sweep --loop`, next to the server (docker-compose does this);
  * a timer that opens /cron/housekeeping with the CRON_SECRET (Vercel's cron jobs do this);
  * by itself, after answering somebody, when nobody did it in the last minute (BILYON_HOUSEKEEPING=traffic). For hosts
    that only run while somebody is there, which is exactly when it matters.
"""
from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Callable
from typing import Any

from asgiref.sync import async_to_sync
from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.http import require_GET

from apps.core.background import later

log = logging.getLogger("bilyon.housekeeping")
EVERY_SECONDS = 60
_asked_at = 0.0


def _finish_gestures() -> int:
    from channels.layers import get_channel_layer

    from apps.gestures import services as gestures
    from apps.gestures.consumers import group_name

    stale = gestures.sweep_stale()
    layer = get_channel_layer()
    for sid, events in stale:
        for ev in events:
            async_to_sync(layer.group_send)(group_name(sid), {"type": "gesture.event", "event": ev})
    return len(stale)


def _forget_expired() -> int:
    from apps.core import pgshared

    return pgshared.forget_expired() if settings.SHARED_STATE == "postgres" else 0


def jobs() -> list[tuple[str, Callable[[], Any]]]:
    from apps.agents import services as agents
    from apps.billing import services as billing
    from apps.bills import services as bills
    from apps.disputes import services as disputes
    from apps.links import services as links
    from apps.merchants import services as merchants
    from apps.merchants import webhooks
    from apps.methods import services as methods
    from apps.offline import services as offline
    from apps.settlements import bulk, transfers
    from apps.settlements import services as settlements

    return [
        ("links refunded", links.sweep_expired),
        ("allowances released", offline.sweep_releasable),
        ("gestures finished", _finish_gestures),
        ("telebirr/M-PESA/cards", methods.sweep),
        ("checkouts expired", merchants.expire_due),
        ("holds released", merchants.release_uncaptured),
        ("subscriptions", billing.renew_due),
        ("invoice reminders", billing.remind_overdue),
        ("bills reconciled", bills.reconcile_pending),
        ("disputes expired", disputes.expire_unanswered),
        ("scheduled payouts", settlements.run_scheduled),
        ("cash-out codes expired", agents.expire_due),
        ("bank payouts", settlements.poll_in_transit),
        ("bulk payouts", bulk.sweep),
        ("transfers to banks", transfers.sweep),
        ("webhooks sent", webhooks.deliver_due),
        ("shared values forgotten", _forget_expired),
    ]


def run() -> dict[str, Any]:
    """Every job once. One that fails doesn't keep the others from their work; it gets its turn again next time."""
    done: dict[str, Any] = {}
    for name, job in jobs():
        try:
            done[name] = job()
        except Exception:  # noqa: BLE001
            log.exception("housekeeping: %s failed", name)
            done[name] = "failed"
    return done


def _run_if_due() -> None:
    if cache.add("housekeeping", int(time.time()), timeout=EVERY_SECONDS - 5):  # one copy of the server at a time
        run()


class HousekeepingMiddleware:
    """Runs the housekeeping after an answer, if it is due and this server has nobody else to do it."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        global _asked_at
        response = self.get_response(request)
        if settings.BILYON["HOUSEKEEPING"] == "traffic" and time.monotonic() - _asked_at > EVERY_SECONDS / 2:
            _asked_at = time.monotonic()
            later(_run_if_due)
        return response


@require_GET
def cron(request: HttpRequest) -> HttpResponse:
    """For a timer outside. Vercel sends its CRON_SECRET along; nobody else knows it."""
    secret = settings.BILYON["CRON_SECRET"]
    given = request.headers.get("Authorization", "")
    if not secret or not secrets.compare_digest(given.encode(), f"Bearer {secret}".encode()):
        return JsonResponse({"error": "not allowed"}, status=401)
    done = run()
    return JsonResponse({"ok": "failed" not in done.values()}, status=200)
