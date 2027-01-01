"""Ledger integrity check for cron / monitoring: exits 1 if any check fails."""

from __future__ import annotations

import sys

from django.core.management.base import BaseCommand

from apps.ledger import reconcile


class Command(BaseCommand):
    help = "Verify the ledger: balanced entries, balances = postings, zero trial balance, sub-ledgers tie out."

    def handle(self, *args, **opts):  # type: ignore[no-untyped-def]
        report = reconcile.run()
        for c in report["checks"]:
            self.stdout.write(f"{'OK  ' if c['ok'] else 'FAIL'} {c['name']}: {c['detail']}")
        if not report["ok"]:
            sys.exit(1)
