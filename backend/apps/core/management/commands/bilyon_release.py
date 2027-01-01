"""Gets the database ready for a new version, before that version gets its first visitor. Vercel runs it while building
(pyproject.toml, [tool.vercel.scripts]); if it fails, the old version simply stays online.

    python manage.py bilyon_release

Applies the migrations. On an online test system it also opens the demo shop, once, when BILYON_DEMO_PIN says which PIN
its people get.
"""
from __future__ import annotations

import os

import psycopg
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection

from apps.core.pgshared import address

ONE_AT_A_TIME = 7_261_911  # the number of our lock: two builds must not change the tables together


class Command(BaseCommand):
    help = "Apply migrations (and, on an online test system, open the demo shop) before a new version goes live."

    def handle(self, *args, **opts):  # type: ignore[no-untyped-def]
        if os.environ.get("VERCEL_ENV", "production") != "production":
            self.stdout.write("This is a preview, so the live database is left alone.")
            return
        with psycopg.connect(**address(connection.settings_dict)) as gate:
            gate.execute("SELECT pg_advisory_lock(%s)", (ONE_AT_A_TIME,))
            call_command("migrate", interactive=False, stdout=self.stdout)
            self._demo()

    def _demo(self) -> None:
        pin = os.environ.get("BILYON_DEMO_PIN", "")
        if not settings.BILYON["TEST_SYSTEM"] or not pin:
            return
        from apps.accounts.models import User

        if User.objects.filter(handle="sara").exists():  # the last one bilyon_demo makes
            self.stdout.write("The demo shop is open already.")
            return
        call_command("bilyon_demo", pin=pin, guest_pin=os.environ.get("BILYON_DEMO_GUEST_PIN", ""), stdout=self.stdout)
