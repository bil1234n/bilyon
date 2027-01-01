"""Print fresh secrets for .env:  python manage.py bilyon_genkeys >> .env"""
from __future__ import annotations

import secrets

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Generate every secret production needs: four random keys and the offline-money signing key."

    def handle(self, *args, **opts):  # type: ignore[no-untyped-def]
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        self.stdout.write(f"DJANGO_SECRET_KEY={secrets.token_urlsafe(50)}")
        self.stdout.write(f"BILYON_SESSION_SECRET={secrets.token_urlsafe(48)}")
        self.stdout.write(f"BILYON_PIN_PEPPER={secrets.token_urlsafe(48)}")
        self.stdout.write(f"BILYON_DATA_KEY={secrets.token_urlsafe(48)}")
        self.stdout.write('BILYON_SERVER_SIGNING_KEY_PEM="' + pem.strip().replace("\n", "\\n") + '"')
