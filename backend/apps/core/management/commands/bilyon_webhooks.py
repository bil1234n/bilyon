"""Webhook / callback delivery worker. Run one or more with `--loop` (rows are claimed with SKIP LOCKED)."""
from __future__ import annotations

import time

from django.core.management.base import BaseCommand

from apps.merchants import webhooks


class Command(BaseCommand):
    help = "Deliver due merchant webhooks and callbacks once (or forever with --loop)."

    def add_arguments(self, parser):  # type: ignore[no-untyped-def]
        parser.add_argument("--loop", action="store_true", help="Run continuously")
        parser.add_argument("--interval", type=float, default=1.0, help="Idle seconds between polls with --loop")

    def handle(self, *args, **opts):  # type: ignore[no-untyped-def]
        while True:
            n = webhooks.deliver_due()
            if n:
                self.stdout.write(f"delivered {n}")
            if not opts["loop"]:
                return
            if not n:
                time.sleep(opts["interval"])
