"""Typed access to environment variables (12-factor). Reads an optional `.env` file once, never overriding
variables already present in the real environment."""
from __future__ import annotations

import os
from pathlib import Path

_loaded = False


def load_dotenv(path: Path) -> None:
    global _loaded
    if _loaded or not path.exists():
        _loaded = True
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)
    _loaded = True


def env_str(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def env_int(name: str, default: int) -> int:
    v = os.environ.get(name)
    return int(v) if v not in (None, "") else default


def env_float(name: str, default: float) -> float:
    v = os.environ.get(name)
    return float(v) if v not in (None, "") else default


def env_bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v in (None, ""):
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


# What may follow the "?" in a database address. Hosting companies add words of their own there, and PostgreSQL's client
# refuses to connect when it meets one it doesn't know, so only these are passed on.
_PG_OPTIONS = {
    "application_name", "channel_binding", "connect_timeout", "gssencmode", "keepalives", "keepalives_count",
    "keepalives_idle", "keepalives_interval", "options", "ssl_min_protocol_version", "sslcert", "sslcrl", "sslkey",
    "sslmode", "sslnegotiation", "sslrootcert", "target_session_attrs", "tcp_user_timeout",
}


def database_from_url(url: str) -> dict[str, object]:
    """postgres://user:pass@host:port/name?sslmode=require -> Django DATABASES entry (psycopg 3)."""
    from urllib.parse import parse_qs, unquote, urlparse

    u = urlparse(url)
    if u.scheme not in {"postgres", "postgresql", "postgresql+psycopg"}:
        raise ValueError("DATABASE_URL must be a postgres:// URL")
    extra = {k: v[-1] for k, v in parse_qs(u.query).items()}
    host = u.hostname or extra.get("host", "localhost")  # ?host=/folder: a local socket
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": unquote(u.path.lstrip("/")),
        "USER": unquote(u.username or ""),
        "PASSWORD": unquote(u.password or ""),
        "HOST": host,
        "PORT": str(u.port or 5432),
        "OPTIONS": {k: v for k, v in extra.items() if k in _PG_OPTIONS},  # Neon: sslmode and channel_binding
        # Behind PgBouncer (Neon's "-pooler" address) every transaction may land on another connection, so nothing may
        # be left open between two of them.
        "DISABLE_SERVER_SIDE_CURSORS": env_bool("DB_POOLED", "-pooler." in host),
    }
