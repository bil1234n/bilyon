"""Shared memory in PostgreSQL, for running several copies of the server without Redis (BILYON_SHARED_STATE=postgres).

Security leans on this: a signed request may be used once, a PIN may be tried five times, and that has to hold whichever
copy of the server a request lands on. So every answer comes from one SQL statement that the database makes atomic, and
the work is done on connections of its own, outside Django's transactions: when a request fails and is rolled back, the
attempt it made still counts.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterable, Mapping
from typing import Any

import psycopg
from django.core.cache.backends.base import DEFAULT_TIMEOUT, BaseCache
from django.db import connections
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

_pool: ConnectionPool | None = None
_lock = threading.Lock()
LIVE = "(expires_at IS NULL OR expires_at > now())"


def address(settings_dict: Mapping[str, Any]) -> dict[str, Any]:
    """A Django DATABASES entry, in the words PostgreSQL's client uses."""
    options = {k: v for k, v in settings_dict.get("OPTIONS", {}).items() if k != "pool"}
    named = {"dbname": "NAME", "user": "USER", "password": "PASSWORD", "host": "HOST", "port": "PORT"}
    return {**options, **{ours: settings_dict[theirs] for ours, theirs in named.items() if settings_dict.get(theirs)},
            "autocommit": True,
            "prepare_threshold": None}  # PgBouncer gives every statement another connection


def _connections() -> ConnectionPool:
    global _pool
    if _pool is None:
        with _lock:
            if _pool is None:
                _pool = ConnectionPool(kwargs=address(connections["default"].settings_dict), min_size=0, max_size=4,
                                       max_idle=60, timeout=10, num_workers=1, open=True, name="bilyon-shared")
    return _pool


def close() -> None:
    """Let go of the connections (tests, and commands that are about to finish)."""
    global _pool
    with _lock:
        old, _pool = _pool, None
    if old is not None:
        old.close()


def run(sql: str, *args: Any) -> list[tuple[Any, ...]]:
    """One statement, one answer. A connection that died while nobody used it is replaced, once. Asking twice is safe:
    at worst a fresh code looks used, and the phone simply makes another one."""
    for attempt in (1, 2):
        pool = _connections()
        try:
            with pool.connection() as conn:
                cur = conn.execute(sql, args)
                return cur.fetchall() if cur.description else []
        except psycopg.OperationalError:
            if attempt == 2:
                raise
            pool.check()  # throws away every connection that no longer answers
    return []


def tell(topic: str, payload: str) -> None:
    run("SELECT pg_notify(%s, %s)", topic, payload)


def forget_expired() -> int:
    """Called by the housekeeping. Expired rows are already invisible; this only gives the space back."""
    return int(run("WITH gone AS (DELETE FROM shared_values WHERE expires_at <= now() RETURNING 1) "
                   "SELECT count(*) FROM gone")[0][0])


class PostgresCache(BaseCache):
    """Django's cache on the `shared_values` table. Values are JSON, not pickle: nothing read back can run code."""

    def __init__(self, location: str = "", params: dict[str, Any] | None = None) -> None:
        super().__init__(params or {})

    def _key(self, key: str, version: int | None) -> str:
        full = self.make_key(key, version=version)
        return full if len(full) <= 200 else f"{full[:120]}:{hashlib.sha256(full.encode()).hexdigest()}"

    def _seconds(self, timeout: Any) -> float | None:
        """How long to keep it. None: until somebody deletes it."""
        timeout = self.default_timeout if timeout is DEFAULT_TIMEOUT else timeout
        return None if timeout is None else max(0.0, float(timeout))

    def add(self, key: str, value: Any, timeout: Any = DEFAULT_TIMEOUT, version: int | None = None) -> bool:
        """True for exactly one caller, however many ask at the same moment."""
        seconds = self._seconds(timeout)
        if seconds == 0:
            return not self.has_key(key, version=version)
        return bool(run(
            "INSERT INTO shared_values AS s (key, value, expires_at) VALUES (%s, %s, now() + make_interval(secs => %s)) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value, expires_at = excluded.expires_at "
            "WHERE s.expires_at <= now() RETURNING 1", self._key(key, version), Jsonb(value), seconds))

    def get(self, key: str, default: Any = None, version: int | None = None) -> Any:
        rows = run(f"SELECT value FROM shared_values WHERE key = %s AND {LIVE}", self._key(key, version))  # noqa: S608
        return rows[0][0] if rows else default

    def set(self, key: str, value: Any, timeout: Any = DEFAULT_TIMEOUT, version: int | None = None) -> None:
        seconds = self._seconds(timeout)
        if seconds == 0:
            self.delete(key, version=version)
            return
        run("INSERT INTO shared_values (key, value, expires_at) VALUES (%s, %s, now() + make_interval(secs => %s)) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value, expires_at = excluded.expires_at",
            self._key(key, version), Jsonb(value), seconds)

    def touch(self, key: str, timeout: Any = DEFAULT_TIMEOUT, version: int | None = None) -> bool:
        return bool(run(f"UPDATE shared_values SET expires_at = now() + make_interval(secs => %s) "  # noqa: S608
                        f"WHERE key = %s AND {LIVE} RETURNING 1", self._seconds(timeout), self._key(key, version)))

    def delete(self, key: str, version: int | None = None) -> bool:
        """True only for the caller who really removed it: that is how a one-time ticket is spent."""
        rows = run("DELETE FROM shared_values WHERE key = %s RETURNING coalesce(expires_at > now(), true)",
                   self._key(key, version))
        return bool(rows and rows[0][0])

    def incr(self, key: str, delta: int = 1, version: int | None = None) -> int:
        rows = run(f"UPDATE shared_values SET value = to_jsonb((value #>> '{{}}')::bigint + %s) "  # noqa: S608
                   f"WHERE key = %s AND {LIVE} RETURNING (value #>> '{{}}')::bigint", delta, self._key(key, version))
        if not rows:
            raise ValueError(f"Key '{key}' not found")
        return int(rows[0][0])

    def has_key(self, key: str, version: int | None = None) -> bool:
        return bool(run(f"SELECT 1 FROM shared_values WHERE key = %s AND {LIVE}", self._key(key, version)))  # noqa: S608

    def get_many(self, keys: Iterable[str], version: int | None = None) -> dict[str, Any]:
        wanted = {self._key(k, version): k for k in keys}
        rows = run(f"SELECT key, value FROM shared_values WHERE key = ANY(%s) AND {LIVE}", list(wanted))  # noqa: S608
        return {wanted[k]: v for k, v in rows}

    def clear(self) -> None:
        run("DELETE FROM shared_values")


def dumps(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
