"""Development secrets. Production refuses to start without real ones (config/settings/production.py).

In development they are made once and kept in backend/.dev-secrets.json (git-ignored, readable only by you), so
sessions, PINs and offline money keep working after a restart."""
from __future__ import annotations

import json
import logging
import os
import secrets as _secrets
from pathlib import Path
from typing import Any

log = logging.getLogger("bilyon.config")
FILE = Path(os.environ.get("BILYON_DEV_SECRETS_FILE") or Path(__file__).resolve().parents[2] / ".dev-secrets.json")


def _new_signing_key() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    return ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def _load() -> dict[str, str]:
    try:
        saved = json.loads(FILE.read_text())
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def ensure_dev_secrets(bilyon: dict[str, Any], secret_key: str, quiet: bool = False) -> str:
    """Fill in whatever the environment didn't provide. `quiet` (tests) never touches the disk."""
    saved = {} if quiet else _load()
    values = {
        "DJANGO_SECRET_KEY": secret_key or saved.get("DJANGO_SECRET_KEY") or _secrets.token_urlsafe(50),
        "SESSION_SECRET": bilyon["SESSION_SECRET"] or saved.get("SESSION_SECRET") or _secrets.token_urlsafe(48),
        "PIN_PEPPER": bilyon["PIN_PEPPER"] or saved.get("PIN_PEPPER") or _secrets.token_urlsafe(48),
        "DATA_KEY": bilyon["DATA_KEY"] or saved.get("DATA_KEY") or _secrets.token_urlsafe(48),
        "SERVER_SIGNING_KEY_PEM": (bilyon["SERVER_SIGNING_KEY_PEM"] or saved.get("SERVER_SIGNING_KEY_PEM")
                                   or _new_signing_key()),
    }
    if not quiet and any(saved.get(k) != v for k, v in values.items()):
        try:
            fd = os.open(FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(values, f, indent=1)
            log.info("Development secrets saved in %s. Never use them in production.", FILE)
        except OSError:
            log.warning("Couldn't save development secrets; people will be signed out when the server restarts")
    for name in ("SESSION_SECRET", "PIN_PEPPER", "DATA_KEY", "SERVER_SIGNING_KEY_PEM"):
        bilyon[name] = values[name]
    return values["DJANGO_SECRET_KEY"]
