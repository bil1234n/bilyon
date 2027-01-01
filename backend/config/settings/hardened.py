"""What every server that strangers can reach must have, whether its money is real (production.py) or pretend
(online.py): secrets from the environment, cookies and pages over https only, rate limits that all copies share."""
import os

from django.core.exceptions import ImproperlyConfigured

from apps.core.env import env_bool, env_int

from .base import *  # noqa: F401,F403
from .base import ALLOWED_HOSTS, BILYON, SECRET_KEY, SHARED_STATE

DEBUG = False

_missing = [name for name, value in {
    "DJANGO_SECRET_KEY": SECRET_KEY,
    "BILYON_SESSION_SECRET": BILYON["SESSION_SECRET"],
    "BILYON_SERVER_SIGNING_KEY_PEM": BILYON["SERVER_SIGNING_KEY_PEM"],
    "BILYON_PIN_PEPPER": BILYON["PIN_PEPPER"],  # without it a leaked database gives up every PIN
    "BILYON_DATA_KEY": BILYON["DATA_KEY"],      # encrypts ID documents and connector credentials
    "DATABASE_URL": os.environ.get("DATABASE_URL"),
}.items() if not value]
if _missing:
    raise ImproperlyConfigured(f"Missing required environment variables: {', '.join(_missing)}")
if SHARED_STATE == "memory":
    # Replay protection and throttling must be shared by all workers, or each one keeps its own (weaker) count.
    raise ImproperlyConfigured("Set REDIS_URL, or BILYON_SHARED_STATE=postgres to keep rate limits in the database")
for _name in ("SESSION_SECRET", "PIN_PEPPER", "DATA_KEY"):
    if len(BILYON[_name].encode()) < 32:
        raise ImproperlyConfigured(f"BILYON_{_name} must be at least 32 bytes")
if len({BILYON["SESSION_SECRET"], BILYON["PIN_PEPPER"], BILYON["DATA_KEY"], SECRET_KEY}) < 4:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY, BILYON_SESSION_SECRET, BILYON_PIN_PEPPER and BILYON_DATA_KEY "
                               "must all be different")
if "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must name your real hosts")
if not BILYON["PUBLIC_URL"].startswith("https://"):
    raise ImproperlyConfigured("BILYON_PUBLIC_URL must be this server's public https:// address")

BILYON["WEBHOOK_ALLOW_PRIVATE"] = False  # webhooks never reach private / loopback / link-local addresses

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_NAME = "__Host-bilyon"  # the browser only sends it to this exact host, over HTTPS
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_NAME = "__Host-bilyon-csrf"
X_FRAME_OPTIONS = "DENY"
LOGGING["handlers"]["console"]["formatter"] = "json"  # noqa: F405
