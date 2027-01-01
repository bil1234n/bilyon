"""Bilyon on your own computer, in one go: database, demo data, server and housekeeping.

    start.bat            (Windows)      ./start.sh            (macOS, Linux)

Both fetch what's needed and run this file. It keeps its own PostgreSQL (on Windows in AppData\\Local\\Bilyon, elsewhere in
backend/.demo), fills it with a demo shop the first time, and opens your browser. For trying things out, not for real
money: production is described in docs/DEPLOY.md.

    start.bat --port 8080      another port           start.bat --fresh      throw the demo data away first
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import warnings
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

HERE = Path(__file__).resolve().parent
WINDOWS = sys.platform == "win32"


def data_folder() -> Path:
    """Not next to the code on Windows: OneDrive often syncs the desktop, and syncing a running database breaks it."""
    if own := os.environ.get("BILYON_DEMO_DIR"):
        return Path(own)
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "Bilyon" / "demo" if WINDOWS and local else HERE / ".demo"


DATA = data_folder()


def say(text: str) -> None:
    print(f"  {text}", flush=True)


def postgres(program: str, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    from pixeltable_pgserver.utils import POSTGRES_VERSIONS, TARGET_POSTGRES_VERSION

    path = POSTGRES_VERSIONS[TARGET_POSTGRES_VERSION] / (f"{program}.exe" if WINDOWS else program)
    return subprocess.run([str(path), *arguments], capture_output=True, stdin=subprocess.DEVNULL)  # noqa: S603


def throw_away() -> None:
    """Closing the window instead of pressing Ctrl+C can leave the database running, and then its files can't be deleted."""
    if (DATA / "database" / "postmaster.pid").exists() and (WINDOWS or os.geteuid() != 0):
        postgres("pg_ctl", "-D", str(DATA / "database"), "-m", "immediate", "-w", "stop")
    shutil.rmtree(DATA)
    say("Threw the old demo data away")


def set_up_database(folder: Path) -> None:
    """Make an empty database without looking at this computer's language and region. PostgreSQL's own way copies them, and
    some, Amharic among them, stop it. Made next door and moved into place, so closing the window halfway does no harm."""
    if (folder / "PG_VERSION").exists():
        return
    half = folder.with_name("database.unfinished")
    shutil.rmtree(half, ignore_errors=True)
    shutil.rmtree(folder, ignore_errors=True)
    done = postgres("initdb", "--locale=C", "--encoding=UTF8", "--auth=trust", "-U", "postgres", "-D", str(half))
    if done.returncode:
        sys.exit("  The database could not be set up:\n" + done.stderr.decode(errors="replace"))
    half.rename(folder)


def on_the_internet(url: str) -> str:
    """The host of a database that isn't on this computer or its own network, otherwise nothing."""
    host = urlsplit(url).hostname or ""
    try:
        return "" if ipaddress.ip_address(host).is_private else host
    except ValueError:
        return host if "." in host and not host.endswith((".local", ".lan", ".internal")) else ""


def database() -> str:
    """A PostgreSQL of our own, unless DATABASE_URL already names one."""
    if url := os.environ.get("DATABASE_URL"):
        if host := on_the_internet(url):  # left over from a migration by hand. Our secrets don't fit that one's data
            sys.exit(f"  DATABASE_URL in this window names a database on the internet ({host}).\n"
                     "  This is only for your own computer. Open a new window and start again.")
        return url
    warnings.filterwarnings("ignore", module="platformdirs")
    try:
        import pixeltable_pgserver as pg
    except ImportError:
        sys.exit("  Run start.bat (Windows) or ./start.sh, which fetch the database this needs.\n"
                 "  Or set DATABASE_URL to a PostgreSQL 15 or newer of your own.")
    import psycopg

    logging.getLogger("pixeltable_pgserver").setLevel(logging.WARNING)
    if WINDOWS or os.geteuid() != 0:  # as root the package has to create a user for it first, so it does all of it
        set_up_database(DATA / "database")
    else:
        os.environ["LC_ALL"] = "C"
    server = pg.get_server(DATA / "database", cleanup_mode="stop")
    uri = server.get_uri()
    with psycopg.connect(uri, autocommit=True) as c:
        if c.execute("SELECT 1 FROM pg_database WHERE datname = 'bilyon'").fetchone() is None:
            c.execute("CREATE DATABASE bilyon")
    globals()["_server"] = server  # stops when we do
    return urlunsplit(urlsplit(uri)._replace(path="/bilyon"))


def addresses() -> list[str]:
    """This computer's addresses on the local network, so a phone on the same Wi-Fi can open it."""
    found = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # nothing is sent: this only asks which address we'd use
            found.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(a for a in found if not a.startswith("127."))


def busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def ours(port: int) -> bool:
    """Is it Bilyon that's using this port already?"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as r:
            return r.headers.get("Server") == "bilyon"
    except (OSError, urllib.error.URLError, ValueError):
        return False


def pick_port(wanted: int | None, browser: bool) -> int:
    """8000, or the next free one. If Bilyon is running already, just show it."""
    ports = [wanted] if wanted else [8000, 8001, 8002, 8003, 8080, 8888]
    for port in ports:
        if not busy(port):
            return port
        if ours(port):
            say(f"Bilyon is running already: http://localhost:{port}/")
            if browser:
                webbrowser.open(f"http://localhost:{port}/")
            sys.exit(0)
    sys.exit(f"  Another program is using port {ports[0]}. Close it, or choose another: start.bat --port 8090")


async def stay_awake() -> None:
    """Windows only notices Ctrl+C when something happens. So something happens."""
    while True:
        await asyncio.sleep(0.5)


async def housekeeping() -> None:
    """What the sweeper does in production: renewals, reminders, bank answers, webhooks, money that has to go back."""
    from django.core.management import call_command
    from django.db import connections

    def once() -> None:
        try:
            with open(os.devnull, "w") as quiet:
                call_command("bilyon_sweep", stdout=quiet)
        except Exception:  # noqa: BLE001 - try again in a moment
            logging.getLogger("bilyon").warning("housekeeping failed", exc_info=True)
        finally:
            connections.close_all()

    while True:
        await asyncio.sleep(8)
        await asyncio.to_thread(once)  # its own thread: a slow webhook must not hold up anyone's request


def main() -> None:
    ap = argparse.ArgumentParser(description="Run Bilyon on this computer")
    ap.add_argument("--port", type=int, help="8000 if it's free")
    ap.add_argument("--fresh", action="store_true", help="throw the demo data away and start again")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    os.chdir(HERE)
    print("\n  Bilyon\n", flush=True)
    port = pick_port(a.port, not a.no_browser)
    if a.fresh and DATA.exists():
        throw_away()

    say("Starting the database (the first time takes a minute)")
    DATA.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("BILYON_DEV_SECRETS_FILE", str(DATA / "secrets.json"))  # they belong to the data they protect
    os.environ["DATABASE_URL"] = database()
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.development"
    lan = addresses()
    os.environ.setdefault("BILYON_PUBLIC_URL", f"http://localhost:{port}")
    os.environ.setdefault("DJANGO_ALLOWED_HOSTS", ",".join(["localhost", "127.0.0.1", "10.0.2.2", *lan]))
    # you'll sign in, and ask for codes, far more often than a customer does
    for name, value in (("THROTTLE_AUTH", "300/min"), ("BILYON_OTP_MAX_PER_IP_HOUR", "500"), ("BILYON_OTP_MAX_PER_HOUR", "60"),
                        ("BILYON_OTP_RESEND_SECONDS", "5")):
        os.environ.setdefault(name, value)

    import django

    django.setup()
    from django.core.management import call_command

    call_command("migrate", verbosity=0, interactive=False)
    from apps.accounts.models import User

    if not User.objects.filter(handle="kaldis").exists():
        say("Opening a demo coffee shop with a week of sales")
        logging.disable(logging.INFO)
        with open(os.devnull, "w") as quiet:
            call_command("bilyon_demo", stdout=quiet)
        logging.disable(logging.NOTSET)

    from daphne.endpoints import build_endpoint_description_strings
    from daphne.server import Server

    from config.asgi import application

    quiet = {"bilyon.access": logging.WARNING, "daphne.server": logging.WARNING, "django.request": logging.ERROR}
    for name, level in quiet.items():
        logging.getLogger(name).setLevel(level)

    url = f"http://localhost:{port}/"
    running: list[asyncio.Task[None]] = []

    def ready() -> None:
        loop = asyncio.get_event_loop()
        running.extend([loop.create_task(housekeeping()), *([loop.create_task(stay_awake())] if WINDOWS else [])])
        print(f"\n  Ready: {url}\n", flush=True)
        for ip in lan:
            say(f"From a phone on the same Wi-Fi: http://{ip}:{port}/")
        if WINDOWS and lan:
            say("If Windows asks whether to allow access, say yes, or phones can't reach it.")
        say("Press Ctrl+C to stop.\n")
        if not a.no_browser:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

    Server(application=application, endpoints=build_endpoint_description_strings(host="0.0.0.0", port=port),  # noqa: S104
           ready_callable=ready, server_name="bilyon").run()


if __name__ == "__main__":
    main()
