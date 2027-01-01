"""PIN hashing. Six digits are only a million guesses, so a plain password hash would fall in minutes if the database
leaked. The PIN is therefore first keyed with a secret *pepper* that is not in the database (HMAC-SHA256, bound to
the user), and the result is stretched with Argon2id. Without the pepper the hashes can't be guessed at all.

Stored form: `v2$<pepper id>$<django argon2id hash>`. Older PBKDF2 hashes still verify and are upgraded on the next
correct PIN.
"""
from __future__ import annotations

import hashlib
import hmac
import uuid

from django.conf import settings
from django.contrib.auth.hashers import Argon2PasswordHasher, check_password, make_password

from apps.core.crypto.keys import _derive
from apps.core.crypto.tokens import b64u


class PinArgon2Hasher(Argon2PasswordHasher):
    """32 MiB, 3 passes: slow enough for a pepper leak to matter, light enough for a small server under load."""

    algorithm = "argon2pin"
    time_cost = 3
    memory_cost = 32 * 1024
    parallelism = 1


def _peppers() -> dict[str, str]:
    """{id: secret}, current first. Falls back to a key derived from the session secret in development."""
    b = settings.BILYON
    out = {b.get("PIN_PEPPER_ID", "1"): b.get("PIN_PEPPER") or b["SESSION_SECRET"]}
    out.update(b.get("PIN_PEPPER_PREVIOUS", {}))
    return out


def _keyed(user_id: uuid.UUID, pin: str, pepper: str) -> str:
    key = _derive(pepper, "pin-pepper")
    return b64u(hmac.new(key, f"{user_id}|{pin}".encode(), hashlib.sha256).digest())


def hash_pin(user_id: uuid.UUID, pin: str) -> str:
    pid, pepper = next(iter(_peppers().items()))
    return f"v2${pid}${make_password(_keyed(user_id, pin, pepper), hasher=settings.BILYON['PIN_HASHER'])}"


def verify_pin(user_id: uuid.UUID, pin: str, stored: str) -> tuple[bool, bool]:
    """Returns (correct, should be re-hashed)."""
    if not stored.startswith("v2$"):
        ok = check_password(pin, stored)
        return ok, ok
    _, pid, encoded = stored.split("$", 2)
    peppers = _peppers()
    if pid not in peppers:
        return False, False
    ok = check_password(_keyed(user_id, pin, peppers[pid]), encoded)
    return ok, ok and pid != next(iter(peppers))
