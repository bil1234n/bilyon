"""The housekeeping (apps/core/housekeeping.py) from a terminal, a cron job, or with `--loop` next to the server."""
from __future__ import annotations

import time

from django.core.management.base import BaseCommand

from apps.core import housekeeping


class Command(BaseCommand):
    help = "Run Bilyon's housekeeping once (or forever with --loop)."

    def add_arguments(self, parser):  # type: ignore[no-untyped-def]
        parser.add_argument("--loop", action="store_true", help="Run continuously")
        parser.add_argument("--interval", type=float, default=30.0, help="Seconds between runs with --loop")

    def handle(self, *args, **opts):  # type: ignore[no-untyped-def]
        while True:
            self.stdout.write(" ".join(f"{name}={n}" for name, n in housekeeping.run().items()))
            if not opts["loop"]:
                return
            time.sleep(opts["interval"])
