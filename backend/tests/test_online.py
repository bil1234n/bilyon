"""The test system on the internet (Vercel and Neon): what it refuses, what it tells people, and its housekeeping."""
from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import subprocess
import sys
import threading
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path
from typing import Any

import pytest
from django.core.management import CommandError, call_command

from apps.accounts import phone as phone_svc
from apps.accounts.models import OtpChallenge
from apps.core import background, housekeeping
from apps.core.env import database_from_url
from apps.core.secrets import _new_signing_key
from tests.softphone import SoftPhone

BACKEND = Path(__file__).resolve().parents[1]
CODE = "395172"
# what a project on Vercel has: the first five made once, the rest from Vercel and Neon
VERCEL = {
    "DJANGO_SECRET_KEY": "a" * 50, "BILYON_SESSION_SECRET": "b" * 48, "BILYON_PIN_PEPPER": "c" * 48,
    "BILYON_DATA_KEY": "d" * 48, "BILYON_SERVER_SIGNING_KEY_PEM": _new_signing_key().replace("\n", "\\n"),
    "BILYON_TEST_CODE": CODE, "VERCEL": "1", "VERCEL_ENV": "production",
    "VERCEL_PROJECT_PRODUCTION_URL": "bilyon.vercel.app", "VERCEL_URL": "bilyon-a1b2.vercel.app",
    "DATABASE_URL": "postgres://u:p@ep-cool-1-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require",
    "DATABASE_URL_UNPOOLED": "postgres://u:p@ep-cool-1.eu-central-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require",
}


def start(show: str = "s.ENVIRONMENT", **env: str) -> str:
    """Start with exactly this environment, the way the server does, and print one thing (or why it refused)."""
    code = f"import config.asgi; from django.conf import settings as s; print({show})"
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "VIRTUAL_ENV", "SYSTEMROOT")}
    out = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env={**keep, **env}, capture_output=True, text=True)
    return out.stdout.strip() or out.stderr.strip().splitlines()[-1]


def without(*names: str) -> dict[str, str]:
    return {k: v for k, v in VERCEL.items() if k not in names}


# --- settings ------------------------------------------------------------------------------------------------------
def test_vercel_and_neon_are_enough_to_start() -> None:
    assert start(**VERCEL) == "online-test"  # never development settings, which show error details to strangers
    assert start("s.DEBUG, s.ALLOWED_HOSTS, s.PUBLIC_URL, s.BILYON['RP_ID'], s.BILYON['TRUSTED_PROXY_COUNT']", **VERCEL) == (
        "False ['bilyon.vercel.app', 'bilyon-a1b2.vercel.app'] https://bilyon.vercel.app bilyon.vercel.app 1")
    db = json.loads(start("__import__('json').dumps([s.DATABASES['default'], s.DIRECT_DATABASE, s.CACHES, s.CHANNEL_LAYERS])",
                          **VERCEL))
    pooled, direct, caches, layers = db
    assert pooled["HOST"].endswith("-pooler.eu-central-1.aws.neon.tech") and pooled["DISABLE_SERVER_SIDE_CURSORS"] is True
    assert pooled["OPTIONS"]["sslmode"] == "require" and pooled["OPTIONS"]["channel_binding"] == "require"
    assert pooled["CONN_MAX_AGE"] == 0 and pooled["OPTIONS"]["pool"]["max_size"] == 10
    assert "-pooler" not in direct["HOST"] and direct["OPTIONS"]["sslmode"] == "require"
    assert "pgshared" in caches["default"]["BACKEND"] and "pglayer" in layers["default"]["BACKEND"]
    with_redis = start("s.CACHES['default']['BACKEND'], s.CHANNEL_LAYERS['default']['BACKEND']",
                       **VERCEL, KV_URL="rediss://default:x@eu1.upstash.io:6379")
    assert with_redis == "django.core.cache.backends.redis.RedisCache channels_redis.core.RedisChannelLayer"


def test_it_refuses_to_start_unsafely() -> None:
    for name in ("DJANGO_SECRET_KEY", "BILYON_PIN_PEPPER", "BILYON_SERVER_SIGNING_KEY_PEM", "DATABASE_URL",
                 "BILYON_TEST_CODE"):
        assert name in start(**without(name))
    for weak in ("12345", "111111", "112211", "abcdef"):
        assert "six digits" in start(**{**VERCEL, "BILYON_TEST_CODE": weak})
    assert "real money" in start(**VERCEL, BILYON_TELEBIRR="live")
    assert "real money" in start(**VERCEL, BILYON_PAYOUT_PROVIDER="http")
    assert "https://" in start(**VERCEL, BILYON_PUBLIC_URL="http://bilyon.example")
    assert "BILYON_SHARED_STATE" in start(**VERCEL, BILYON_SHARED_STATE="memory")
    # a test code never reaches real money
    assert "BILYON_TEST_CODE opens every account" in start(
        **VERCEL, DJANGO_SETTINGS_MODULE="config.settings.production", TRUSTED_PROXY_COUNT="1", BILYON_SHARED_STATE="postgres",
        DJANGO_ALLOWED_HOSTS="pay.example.et", BILYON_PUBLIC_URL="https://pay.example.et",
        BILYON_SMS_WEBHOOK_URL="https://sms.example.et")


def test_database_addresses() -> None:
    d = database_from_url("postgres://us%40er:p%2Fw@db.example:6543/my%20db?sslmode=verify-full&pgbouncer=true&foo=1")
    assert (d["USER"], d["PASSWORD"], d["HOST"], d["PORT"], d["NAME"]) == ("us@er", "p/w", "db.example", "6543", "my db")
    assert d["OPTIONS"] == {"sslmode": "verify-full"}  # words PostgreSQL doesn't know would stop it from connecting
    assert d["DISABLE_SERVER_SIDE_CURSORS"] is False


# --- signing in with the test code -----------------------------------------------------------------------------------
@pytest.fixture
def online(settings: Any) -> Any:
    settings.BILYON = {**settings.BILYON, "TEST_SYSTEM": True, "TEST_CODE": CODE, "SANDBOX_OTP": False, "WEB_APP": True}
    return settings


@pytest.mark.django_db
def test_only_who_knows_the_test_code_gets_in(online: Any, client: Any, monkeypatch: Any) -> None:
    logged: list[str] = []
    monkeypatch.setattr(phone_svc.log, "info", lambda text, *args: logged.append(text % args))
    p = SoftPhone("0911300077")
    o = p.post("/v1/auth/phone/start", {"phone": p.number, "purpose": "sign_in"})
    assert o.json()["test_code"] is True and CODE not in o.text
    assert len(logged) == 1 and CODE not in logged[0] and "not sent" in logged[0]  # other people can read a host's log
    wrong = p.post("/v1/auth/phone/verify", {"otp_id": o.json()["otp_id"], "code": "111112"})
    assert wrong.status_code == 401
    right = p.post("/v1/auth/phone/verify", {"otp_id": o.json()["otp_id"], "code": CODE})
    assert right.status_code == 200 and right.json()["ticket"]
    assert OtpChallenge.objects.count() == 1


@pytest.mark.django_db
def test_every_page_says_it_is_a_test(online: Any, client: Any) -> None:
    for path in ("/", "/dashboard/login"):
        page = client.c.get(path)
        assert "Test system. The money is pretend." in page.content.decode()
        assert page.headers["X-Robots-Tag"] == "noindex, nofollow"
    start_page = client.c.get("/").content.decode()
    assert "482915" not in start_page and CODE not in start_page
    assert client.c.get("/v1/time").json()["test_system"] is True
    online.BILYON = {**online.BILYON, "TEST_SYSTEM": False}
    assert "Test system" not in client.c.get("/dashboard/login").content.decode()
    assert client.c.get("/v1/time").json()["test_system"] is False


@pytest.mark.django_db
def test_the_demo_shop_never_opens_online_with_the_usual_pin(online: Any) -> None:
    with pytest.raises(CommandError, match="Choose others"):
        call_command("bilyon_demo")
    with pytest.raises(CommandError, match="Choose others"):
        call_command("bilyon_demo", pin="730264")  # the guest PIN is still the usual one


# --- putting a new version online --------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_a_preview_leaves_the_live_database_alone(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setenv("VERCEL_ENV", "preview")
    call_command("bilyon_release")
    assert "left alone" in capsys.readouterr().out


def test_start_bat_keeps_away_from_the_online_database(monkeypatch: Any) -> None:
    import start

    monkeypatch.setenv("DATABASE_URL", "postgresql://bilyon:x@ep-quiet-sea-1.eu-central-1.aws.neon.tech/bilyon?sslmode=require")
    with pytest.raises(SystemExit, match="on the internet"):
        start.database()
    for host in ("localhost:5432", "127.0.0.1", "[::1]:5432", "192.168.1.20", "db", ""):
        monkeypatch.setenv("DATABASE_URL", ours := f"postgres://bilyon:x@{host}/bilyon")
        assert start.database() == ours


def test_one_list_of_packages() -> None:
    """uv.lock (Vercel) and requirements.lock (Docker, start.bat) must install the same versions."""
    pins = re.findall(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?==([^\s\\;]+)", (BACKEND / "requirements.lock").read_text(), re.M)
    locked: dict[str, set[str]] = {}
    for p in tomllib.loads((BACKEND / "uv.lock").read_text())["package"]:
        locked.setdefault(p["name"], set()).add(p["version"] if "version" in p else "")
    assert len(pins) > 40
    assert [(n, v) for n, v in pins if v not in locked.get(n.lower(), set())] == []
    project = tomllib.loads((BACKEND / "pyproject.toml").read_text())["project"]["dependencies"]
    names = {re.split(r"[\[<>=~!]", d)[0].lower() for d in project}
    assert names <= {n.lower() for n, _ in pins}


def test_every_package_the_code_uses_is_on_the_list() -> None:
    """One that is only there by chance (installed for something else) is missing on the next computer."""
    listed = {re.split(r"[\[<>=~!]", d)[0].lower().replace("_", "-") for d in
              tomllib.loads((BACKEND / "pyproject.toml").read_text())["project"]["dependencies"]}
    comes_with = {"asgiref": "django", "psycopg-pool": "psycopg"}
    from_package = packages_distributions()
    missing = set()
    for path in [*(BACKEND / "apps").rglob("*.py"), *(BACKEND / "config").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            modules = ([a.name for a in node.names] if isinstance(node, ast.Import)
                       else [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else [])
            for top in {m.split(".")[0] for m in modules} - set(sys.stdlib_module_names) - {"apps", "config"}:
                dists = {d.lower().replace("_", "-") for d in from_package.get(top, [])}
                if not {comes_with.get(d, d) for d in dists} & listed:
                    missing.add(f"{top} ({path.name})")
    assert not missing


def test_vercel_ships_every_page() -> None:
    """Its builder leaves out folders called "public", without saying so."""
    assert [p for p in BACKEND.rglob("public") if p.is_dir() and ".venv" not in p.parts] == []
    conf = json.loads((BACKEND / "vercel.json").read_text())
    assert conf["framework"] == "django" and "config/asgi.py" in conf["functions"]
    assert conf["crons"][0]["path"] == "/cron/housekeeping"


# --- housekeeping -------------------------------------------------------------------------------------------------------
@pytest.mark.django_db
def test_only_the_timer_may_start_the_housekeeping(client: Any, settings: Any, monkeypatch: Any) -> None:
    ran: list[int] = []
    monkeypatch.setattr(housekeeping, "jobs", lambda: [("one", lambda: ran.append(1))])
    assert client.c.get("/cron/housekeeping").status_code == 401  # no secret set: nobody can
    assert client.c.get("/cron/housekeeping", headers={"Authorization": "Bearer "}).status_code == 401
    settings.BILYON = {**settings.BILYON, "CRON_SECRET": "s" * 32}
    assert client.c.get("/cron/housekeeping", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert ran == []
    r = client.c.get("/cron/housekeeping", headers={"Authorization": f"Bearer {'s' * 32}"})
    assert r.status_code == 200 and r.json() == {"ok": True} and ran == [1]


@pytest.mark.django_db
def test_one_broken_job_does_not_stop_the_others(monkeypatch: Any) -> None:
    def broken() -> None:
        raise RuntimeError("no answer")

    monkeypatch.setattr(housekeeping, "jobs", lambda: [("a", lambda: 1), ("b", broken), ("c", lambda: 3)])
    assert housekeeping.run() == {"a": 1, "b": "failed", "c": 3}


@pytest.mark.django_db
def test_visitors_keep_the_housekeeping_going(client: Any, settings: Any, monkeypatch: Any) -> None:
    ran: list[int] = []
    monkeypatch.setattr(housekeeping, "run", lambda: ran.append(1))
    monkeypatch.setattr(housekeeping, "_asked_at", -1e9)
    client.c.get("/v1/time")
    assert ran == []  # a server with its own worker doesn't need it
    settings.BILYON = {**settings.BILYON, "HOUSEKEEPING": "traffic"}
    client.c.get("/v1/time")
    client.c.get("/v1/time")
    monkeypatch.setattr(housekeeping, "_asked_at", -1e9)  # another copy of the server, within the same minute
    client.c.get("/v1/time")
    assert ran == [1]


@pytest.mark.django_db
def test_every_housekeeping_job_runs() -> None:
    assert "failed" not in housekeeping.run().values()


def test_small_jobs_end_before_the_server_may_sleep(settings: Any) -> None:
    settings.BILYON = {**settings.BILYON, "RUN_INLINE": False}
    gate, done = threading.Event(), []

    async def answer() -> None:
        background.later(lambda: (gate.wait(5), done.append(1)))
        waiting = asyncio.create_task(background.finish())
        await asyncio.sleep(0.05)
        assert not waiting.done()
        gate.set()
        await waiting
        assert done == [1]

    asyncio.run(answer())
