"""Shared Django settings. Environment-specific modules import * from here and override."""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import certifi
from django.core.exceptions import ImproperlyConfigured

from apps.core.env import (
    database_from_url,
    env_bool,
    env_float,
    env_int,
    env_list,
    env_str,
    load_dotenv,
)

# whitenoise hands files over in one piece, which is fine for our small ones
warnings.filterwarnings("ignore", message="StreamingHttpResponse must consume synchronous iterators")

BASE_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = env_str("DJANGO_SECRET_KEY")
DEBUG = False
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,10.0.2.2")

INSTALLED_APPS = [
    "daphne",  # must precede staticfiles so `runserver` serves ASGI (WebSockets)
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "drf_spectacular",
    "channels",
    "drf_spectacular_sidecar",
    "apps.core",
    "apps.accounts",
    "apps.ledger",
    "apps.fx",
    "apps.offline",
    "apps.social",
    "apps.links",
    "apps.gestures",
    "apps.split",
    "apps.miniapps",
    "apps.events",
    "apps.requests",
    "apps.risk",
    "apps.merchants",
    "apps.billing",
    "apps.dashboard",
    "apps.compliance",
    "apps.bills",
    "apps.notifications",
    "apps.disputes",
    "apps.settlements",
    "apps.agents",
    "apps.guestpay",
    "apps.methods",
]

MIDDLEWARE = [
    "apps.core.middleware.RequestIdMiddleware",
    "apps.core.middleware.HealthMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # serves admin/OpenAPI static assets
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.middleware.AccessLogMiddleware",
    "apps.core.housekeeping.HousekeepingMiddleware",
]

ROOT_URLCONF = "config.urls"
ASGI_APPLICATION = "config.asgi.application"
WSGI_APPLICATION = "config.wsgi.application"
APPEND_SLASH = False  # the public API has no trailing slashes

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context.site",
            ]
        },
    }
]

_database = database_from_url(env_str("DATABASE_URL", "postgres://bilyon:bilyon@localhost:5432/bilyon"))
DATABASES = {
    "default": {
        **_database,
        "CONN_MAX_AGE": env_int("DB_CONN_MAX_AGE", 60),
        "CONN_HEALTH_CHECKS": True,
        "ATOMIC_REQUESTS": False,  # money paths manage their own transactions explicitly
    }
}
# config/asgi.py says when this is the server and not a command. The server answers every request in a thread of its own,
# so a connection kept "per thread" would never be used again: they share a small set instead.
SERVING = env_bool("BILYON_SERVING")
DB_POOL_SIZE = env_int("DB_POOL_SIZE", 10 if SERVING else 0)
if DB_POOL_SIZE:
    DATABASES["default"]["CONN_MAX_AGE"] = 0
    DATABASES["default"]["OPTIONS"] = {**_database["OPTIONS"], "pool": {  # type: ignore[dict-item]
        "min_size": 0, "max_size": DB_POOL_SIZE, "max_idle": 60, "timeout": 15, "num_workers": 2}}
# Neon gives two addresses: a pooled one for the website, and this direct one for what needs a connection of its own
# (migrations, and listening for live messages).
DIRECT_DATABASE = database_from_url(env_str("DATABASE_URL_UNPOOLED")) if env_str("DATABASE_URL_UNPOOLED") else None

AUTH_USER_MODEL = "accounts.User"
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",  # staff passwords
    "apps.accounts.pins.PinArgon2Hasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
# Django's own admin reads and writes tables directly, past the audit log and maker-checker rules of the staff
# console, so it is only there when you ask for it.
DJANGO_ADMIN_ENABLED = env_bool("DJANGO_ADMIN_ENABLED", False)

LANGUAGE_CODE = "en-us"
TIME_ZONE = env_str("BILYON_TIME_ZONE", "Africa/Addis_Ababa")  # what "today" means, and the times on pages
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# --- Django REST Framework -----------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.core.authentication.BearerSessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "apps.core.errors.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "apps.core.schema.BilyonAutoSchema",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.ScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env_str("THROTTLE_ANON", "120/min"),
        "user": env_str("THROTTLE_USER", "600/min"),
        "auth": env_str("THROTTLE_AUTH", "30/min"),
    },
    "UNAUTHENTICATED_USER": None,
    "NUM_PROXIES": env_int("TRUSTED_PROXY_COUNT", 0),  # throttles count real addresses, not a typed-in header
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Bilyon Payment Gateway API",
    "DESCRIPTION": (
        "Take payments from Bilyon wallets, telebirr, M-PESA and cards.\n\n"
        "**Businesses** call with a secret key: `Authorization: Bearer bsk_live_...` (or `bsk_test_...`, where no money moves). "
        "Amounts are whole numbers in santim: 12500 is Br 125.00. Send an `Idempotency-Key` with everything that moves money "
        "and you can retry safely. Trust a payment only after a signed webhook or `GET /v1/checkout/verify/{tx_ref}`.\n\n"
        "**The app** signs in with a phone's own key and signs every request it makes; those endpoints refuse API keys."),
    "VERSION": "2.0.0",
    # Served from here, not from somebody's CDN: our pages only run our own scripts
    "POSTPROCESSING_HOOKS": ["drf_spectacular.hooks.postprocess_schema_enums", "apps.core.openapi.chapters"],
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "SWAGGER_UI_SETTINGS": {"deepLinking": True, "docExpansion": "none", "filter": True, "defaultModelsExpandDepth": -1},
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

# Only the API answers other origins, only the ones named here, and never with cookies: every caller signs its own
# requests. The app served from /app/ is same-origin and doesn't need any of this.
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "")
CORS_URLS_REGEX = r"^/v1/"
CORS_ALLOW_CREDENTIALS = False
CORS_ALLOW_HEADERS = ("accept", "authorization", "content-type", "bilyon-proof", "idempotency-key", "x-step-up-token",
                      "x-request-id", "bilyon-business", "bilyon-mode")
CORS_EXPOSE_HEADERS = ("x-request-id", "retry-after")

# --- What copies of the server share -------------------------------------------------------------
# Spent one-time codes, rate limits, and live messages between phones. Three places to keep them:
#   redis     fastest, for real traffic. Used when REDIS_URL is set.
#   postgres  the database we already have (apps/core/pgshared.py, pglayer.py). Nothing else to rent.
#   memory    inside this one process: only for development.
REDIS_URL = env_str("REDIS_URL") or env_str("KV_URL")  # KV_URL is what Upstash calls it on Vercel
SHARED_STATE = env_str("BILYON_SHARED_STATE") or ("redis" if REDIS_URL else "memory")
if SHARED_STATE not in {"redis", "postgres", "memory"} or (SHARED_STATE == "redis" and not REDIS_URL):
    raise ImproperlyConfigured("BILYON_SHARED_STATE must be redis (with REDIS_URL), postgres or memory")
_tls = {"ssl_ca_certs": certifi.where()} if REDIS_URL.startswith("rediss://") else {}
CHANNEL_LAYERS = {"default": {
    "redis": {"BACKEND": "channels_redis.core.RedisChannelLayer",
              "CONFIG": {"hosts": [{"address": REDIS_URL, **_tls}], "expiry": 60}},
    "postgres": {"BACKEND": "apps.core.pglayer.PostgresChannelLayer"},
    "memory": {"BACKEND": "channels.layers.InMemoryChannelLayer"},
}[SHARED_STATE]}
CACHES = {"default": {
    "redis": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL, "OPTIONS": _tls},
    "postgres": {"BACKEND": "apps.core.pgshared.PostgresCache"},
    "memory": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"},
}[SHARED_STATE]}

# --- Logging -------------------------------------------------------------------------------------
LOG_LEVEL = env_str("LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_id": {"()": "apps.core.middleware.RequestIdLogFilter"}},
    "formatters": {
        "json": {"()": "apps.core.logging.JsonFormatter"},
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["request_id"],
            "formatter": env_str("LOG_FORMAT", "plain"),
        }
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django.db.backends": {"level": "WARNING"}, "bilyon": {"level": LOG_LEVEL},
        "django.security.DisallowedHost": {"level": "CRITICAL"},  # scanners knock all day; they get a 400, not a log line
    },
}

# --- Bilyon domain settings ----------------------------------------------------------------------
# Where customers reach this server. Links, checkouts and provider callbacks are built from it, never from a request.
PUBLIC_URL = env_str("BILYON_PUBLIC_URL", "http://localhost:8000").rstrip("/")
BILYON = {
    # Secrets. Each use gets its own derived key (apps/core/crypto/keys.py). *_PREVIOUS keep old values readable
    # while you rotate.
    "SESSION_SECRET": env_str("BILYON_SESSION_SECRET"),
    "SESSION_SECRET_PREVIOUS": env_list("BILYON_SESSION_SECRET_PREVIOUS", ""),
    "DATA_KEY": env_str("BILYON_DATA_KEY"),  # encrypts ID documents, 2FA secrets, connector keys at rest
    "DATA_KEY_PREVIOUS": env_list("BILYON_DATA_KEY_PREVIOUS", ""),
    "PIN_PEPPER": env_str("BILYON_PIN_PEPPER"),  # keep it out of the database and its backups
    "PIN_PEPPER_ID": env_str("BILYON_PIN_PEPPER_ID", "1"),
    "PIN_PEPPER_PREVIOUS": json.loads(env_str("BILYON_PIN_PEPPER_PREVIOUS_JSON", "{}")),
    "PIN_HASHER": "argon2pin",
    # How many reverse proxies in front of us append to X-Forwarded-For. 0 = ignore the header.
    "TRUSTED_PROXY_COUNT": env_int("TRUSTED_PROXY_COUNT", 0),
    "HOME_CURRENCY": env_str("BILYON_HOME_CURRENCY", "ETB"),
    "STAFF_REQUIRE_2FA": env_bool("BILYON_STAFF_REQUIRE_2FA", False),  # on by default in production
    "SERVER_SIGNING_KEY_PEM": env_str("BILYON_SERVER_SIGNING_KEY_PEM"),
    "SERVER_SIGNING_KEYS_OTHER": env_list("BILYON_SERVER_SIGNING_KEYS_OTHER_PEM", ""),
    "SERVER_SIGNING_KEYS_LEAKED": env_list("BILYON_SERVER_SIGNING_KEYS_LEAKED_PEM", ""),
    "RP_ID": env_str("BILYON_RP_ID", "localhost"),
    "RP_NAME": env_str("BILYON_RP_NAME", "Bilyon"),
    "RP_ORIGINS": env_list("BILYON_RP_ORIGINS", "http://localhost:8081"),
    "SESSION_TTL_SECONDS": env_int("BILYON_SESSION_TTL_SECONDS", 12 * 3600),  # signed by the phone
    "SESSION_TTL_UNBOUND_SECONDS": env_int("BILYON_SESSION_TTL_UNBOUND_SECONDS", 3600),  # plain bearer token
    "STEP_UP_TTL_SECONDS": env_int("BILYON_STEP_UP_TTL_SECONDS", 120),
    "FX_FEE_BPS": env_int("BILYON_FX_FEE_BPS", 25),
    "FX_QUOTE_TTL_SECONDS": env_int("BILYON_FX_QUOTE_TTL_SECONDS", 30),
    "FX_RATES": json.loads(env_str(
        "BILYON_FX_RATES_JSON",
        '{"USD":1,"EUR":0.92,"GBP":0.79,"KES":129.5,"ETB":125.0,"NGN":1550.0,"JPY":151.2,"INR":83.4}',
    )),
    "FX_RATES_URL": env_str("BILYON_FX_RATES_URL"),
    # All amounts below are in the home currency; other currencies are converted (apps/fx/home.py).
    "STEP_UP_THRESHOLD_MINOR": env_int("BILYON_STEP_UP_THRESHOLD_MINOR", 50_000),
    "STEP_UP_STRONG_MINOR": env_int("BILYON_STEP_UP_STRONG_MINOR", 1_000_000),  # fingerprint/face AND PIN above this
    "SANDBOX_DEPOSITS": env_bool("BILYON_SANDBOX_DEPOSITS", True),
    # Offline money: per load, in total per person, and per touch
    "OFFLINE_ALLOWANCE_MAX_MINOR": env_int("BILYON_OFFLINE_ALLOWANCE_MAX_MINOR", 200_000),
    "OFFLINE_TOTAL_MAX_MINOR": env_int("BILYON_OFFLINE_TOTAL_MAX_MINOR", 300_000),
    "OFFLINE_PAYMENT_MAX_MINOR": env_int("BILYON_OFFLINE_PAYMENT_MAX_MINOR", 100_000),
    "OFFLINE_IDENTITY_TTL_DAYS": env_int("BILYON_OFFLINE_IDENTITY_TTL_DAYS", 14),
    "OFFLINE_ALLOWANCE_TTL_HOURS": env_int("BILYON_OFFLINE_ALLOWANCE_TTL_HOURS", 72),
    "OFFLINE_SYNC_GRACE_DAYS": env_int("BILYON_OFFLINE_SYNC_GRACE_DAYS", 7),
    "GESTURE_RECONNECT_GRACE_SECONDS": env_float("BILYON_GESTURE_RECONNECT_GRACE_SECONDS", 10.0),
    "GESTURE_FLIGHT_TIMEOUT_SECONDS": env_float("BILYON_GESTURE_FLIGHT_TIMEOUT_SECONDS", 15.0),
    "SHAKE_WINDOW_MS": env_int("BILYON_SHAKE_WINDOW_MS", 1500),
    "SHAKE_GEOHASH_PRECISION": env_int("BILYON_SHAKE_GEOHASH_PRECISION", 7),
    "SHAKE_MAX_CLOCK_SKEW_MS": env_int("BILYON_SHAKE_MAX_CLOCK_SKEW_MS", 5000),
    "DEEPLINK_BASE_URL": env_str("BILYON_DEEPLINK_BASE_URL", f"{PUBLIC_URL}/l"),
    "INVITES_PER_DAY": env_int("BILYON_INVITES_PER_DAY", 20),
    "LOOKUPS_PER_HOUR": env_int("BILYON_LOOKUPS_PER_HOUR", 300),
    "PHONE_LOOKUPS_PER_DAY": env_int("BILYON_PHONE_LOOKUPS_PER_DAY", 60),
    "DEEPLINK_MAX_TTL_SECONDS": env_int("BILYON_DEEPLINK_MAX_TTL_SECONDS", 7 * 24 * 3600),
    # Bill aggregator: "sandbox" (deterministic, no credentials) or "http" (signed REST API: apps/bills/providers.py)
    "BILLS_PROVIDER": env_str("BILYON_BILLS_PROVIDER", "sandbox"),
    "BILLS_API_URL": env_str("BILYON_BILLS_API_URL"),
    "BILLS_API_KEY": env_str("BILYON_BILLS_API_KEY"),
    "BILLS_API_SECRET": env_str("BILYON_BILLS_API_SECRET"),
    "BILLS_TIMEOUT_SECONDS": env_float("BILYON_BILLS_TIMEOUT_SECONDS", 12.0),
    "BILLS_PENDING_REVIEW_HOURS": env_int("BILYON_BILLS_PENDING_REVIEW_HOURS", 24),
    # Bank payouts: flat fee per payout, minimum, and the transfer rail ("sandbox" or "http": apps/settlements/rails.py)
    "PAYOUT_FEE_MINOR": env_int("BILYON_PAYOUT_FEE_MINOR", 500),
    "BANK_TRANSFER_FEE_MINOR": env_int("BILYON_BANK_TRANSFER_FEE_MINOR", 500),  # sending from a wallet to a bank
    "PAYOUT_MIN_MINOR": env_int("BILYON_PAYOUT_MIN_MINOR", 10_000),
    "PAYOUT_NEW_ACCOUNT_HOLD_HOURS": env_int("BILYON_PAYOUT_NEW_ACCOUNT_HOLD_HOURS", 24),
    "PAYOUT_PROVIDER": env_str("BILYON_PAYOUT_PROVIDER", "sandbox"),
    "PAYOUT_API_URL": env_str("BILYON_PAYOUT_API_URL"),
    "PAYOUT_API_KEY": env_str("BILYON_PAYOUT_API_KEY"),
    "PAYOUT_API_SECRET": env_str("BILYON_PAYOUT_API_SECRET"),
    # Agents (cash in / cash out): customer cash-out fee, the agent's share of it, cash-in commission, code lifetime
    "CASHOUT_FEE_BPS": env_int("BILYON_CASHOUT_FEE_BPS", 100),
    "CASHOUT_FEE_MIN_MINOR": env_int("BILYON_CASHOUT_FEE_MIN_MINOR", 200),
    "CASHOUT_FEE_MAX_MINOR": env_int("BILYON_CASHOUT_FEE_MAX_MINOR", 5_000),
    "AGENT_CASHOUT_SHARE_BPS": env_int("BILYON_AGENT_CASHOUT_SHARE_BPS", 6_000),
    "AGENT_CASHIN_COMMISSION_BPS": env_int("BILYON_AGENT_CASHIN_COMMISSION_BPS", 50),
    "CASHOUT_CODE_TTL_MINUTES": env_int("BILYON_CASHOUT_CODE_TTL_MINUTES", 30),
    # Disputes: how long a merchant has to respond, and how long after paying a customer can open one
    "DISPUTE_RESPONSE_DAYS": env_int("BILYON_DISPUTE_RESPONSE_DAYS", 7),
    "DISPUTE_WINDOW_DAYS": env_int("BILYON_DISPUTE_WINDOW_DAYS", 60),
    # Platform ceilings (= KYC level 2). Lower KYC levels get the KYC_LIMITS below, never more than these.
    "RISK_MAX_SINGLE_MINOR": env_int("BILYON_RISK_MAX_SINGLE_MINOR", 5_000_000),
    "RISK_DAILY_LIMIT_MINOR": env_int("BILYON_RISK_DAILY_LIMIT_MINOR", 10_000_000),
    # KYC tiers (telebirr-style levels): level -> (single payment, rolling 24 h), minor units
    "KYC_LIMITS": {0: (env_int("BILYON_KYC0_SINGLE_MINOR", 500_000), env_int("BILYON_KYC0_DAILY_MINOR", 1_000_000)),
                   1: (env_int("BILYON_KYC1_SINGLE_MINOR", 2_000_000), env_int("BILYON_KYC1_DAILY_MINOR", 5_000_000))},
    # Fraud rules
    "RISK_VELOCITY_MAX_10MIN": env_int("BILYON_RISK_VELOCITY_MAX_10MIN", 10),
    "RISK_NEW_PAYEE_FLAG_MINOR": env_int("BILYON_RISK_NEW_PAYEE_FLAG_MINOR", 300_000),
    "RISK_HOURLY_MAX_PAYMENTS": env_int("BILYON_RISK_HOURLY_MAX_PAYMENTS", 60),
    "REQUEST_MAX_PENDING": env_int("BILYON_REQUEST_MAX_PENDING", 20),
    "REQUEST_DEFAULT_TTL_SECONDS": env_int("BILYON_REQUEST_DEFAULT_TTL_SECONDS", 7 * 24 * 3600),
    # Phone + PIN sign-in (telebirr-style)
    "DEFAULT_COUNTRY_CODE": env_str("BILYON_DEFAULT_COUNTRY_CODE", "251"),
    "OTP_TTL_SECONDS": env_int("BILYON_OTP_TTL_SECONDS", 300),
    "OTP_RESEND_SECONDS": env_int("BILYON_OTP_RESEND_SECONDS", 30),
    "OTP_MAX_PER_HOUR": env_int("BILYON_OTP_MAX_PER_HOUR", 5),  # per number and network
    "OTP_MAX_PER_IP_HOUR": env_int("BILYON_OTP_MAX_PER_IP_HOUR", 30),
    "SMS_ALLOWED_PREFIXES": env_list("BILYON_SMS_ALLOWED_PREFIXES", "+251"),
    "SMS_APP_HASH": env_str("BILYON_SMS_APP_HASH"),  # Android SMS Retriever hash, for automatic code entry
    "SMS_DOMAIN": env_str("BILYON_SMS_DOMAIN"),  # iPhone fills the code only into this domain's app
    "SANDBOX_OTP": env_bool("BILYON_SANDBOX_OTP", True),  # echo the code in the API response (dev only)
    "TEST_CODE": env_str("BILYON_TEST_CODE"),  # online test systems: the one code that works, instead of SMS
    "SMS_WEBHOOK_URL": env_str("BILYON_SMS_WEBHOOK_URL"),
    "SMS_WEBHOOK_TOKEN": env_str("BILYON_SMS_WEBHOOK_TOKEN"),
    "PIN_MAX_ATTEMPTS": env_int("BILYON_PIN_MAX_ATTEMPTS", 5),
    "PIN_LOCK_SECONDS": env_int("BILYON_PIN_LOCK_SECONDS", 900),
    "MAX_TRUSTED_DEVICES": env_int("BILYON_MAX_TRUSTED_DEVICES", 5),
    "REQUIRE_HARDWARE_KEYS": env_bool("BILYON_REQUIRE_HARDWARE_KEYS", False),  # forced on in production
    "BIO_PIN_MAX_AGE_DAYS": env_int("BILYON_BIO_PIN_MAX_AGE_DAYS", 7),
    "POST_RESET_COOLDOWN_SECONDS": env_int("BILYON_POST_RESET_COOLDOWN_SECONDS", 24 * 3600),
    "POST_RESET_MAX_SINGLE_MINOR": env_int("BILYON_POST_RESET_MAX_SINGLE_MINOR", 10_000),
    "POST_RESET_MAX_TOTAL_MINOR": env_int("BILYON_POST_RESET_MAX_TOTAL_MINOR", 100_000),
    # Paying on somebody else's phone (apps/guestpay)
    "GUEST_PAYMENT_MAX_MINOR": env_int("BILYON_GUEST_PAYMENT_MAX_MINOR", 100_000),
    "GUEST_DAY_MAX_MINOR": env_int("BILYON_GUEST_DAY_MAX_MINOR", 200_000),
    "GUEST_PAYMENT_DEFAULT_MINOR": env_int("BILYON_GUEST_PAYMENT_DEFAULT_MINOR", 50_000),
    "GUEST_DAY_DEFAULT_MINOR": env_int("BILYON_GUEST_DAY_DEFAULT_MINOR", 100_000),
    # Who matches faces and fingerprints: "fayda" (national ID, eSignet), "sandbox", or empty (SMS codes only)
    "IDENTITY_PROVIDER": env_str("BILYON_IDENTITY_PROVIDER", "sandbox"),
    "FAYDA": {
        "CLIENT_ID": env_str("FAYDA_CLIENT_ID"), "PRIVATE_KEY": env_str("FAYDA_PRIVATE_KEY_PEM").replace("\\n", "\n"),
        "KEY_ID": env_str("FAYDA_KEY_ID"), "ISSUER": env_str("FAYDA_ISSUER"),
        "AUTHORIZE_URL": env_str("FAYDA_AUTHORIZE_URL"), "TOKEN_URL": env_str("FAYDA_TOKEN_URL"),
        "JWKS_URL": env_str("FAYDA_JWKS_URL"), "REDIRECT_URI": env_str("FAYDA_REDIRECT_URI"),
        "ACR_VALUES": env_str("FAYDA_ACR_VALUES", "mosip:idp:acr:biometrics"),
    },
    # Ways to pay besides a Bilyon wallet (apps/methods). Each is "live" (needs the credentials below), "sandbox" (pretend;
    # refused in production) or "off". Test-mode payments always use the sandbox.
    "PUBLIC_URL": PUBLIC_URL,
    # The browser version of the app at /app/ and the start page at /. For trying things out: a browser has no security
    # chip, so production never serves them.
    "WEB_APP": False,
    "TEST_SYSTEM": False,  # an online test system says so on every page (config/settings/online.py)
    # Who does the periodic work (apps/core/housekeeping.py): "worker" (bilyon_sweep --loop next to the server) or
    # "traffic" (the server itself, after answering somebody)
    "HOUSEKEEPING": env_str("BILYON_HOUSEKEEPING", "worker"),
    "CRON_SECRET": env_str("CRON_SECRET"),  # opens /cron/housekeeping for a timer outside
    "METHODS": {"telebirr": env_str("BILYON_TELEBIRR", "sandbox"), "mpesa": env_str("BILYON_MPESA", "sandbox"),
                "card": env_str("BILYON_CARDS", "sandbox")},
    "METHOD_FEE_BPS": {"telebirr": env_int("BILYON_TELEBIRR_FEE_BPS", 250), "mpesa": env_int("BILYON_MPESA_FEE_BPS", 250),
                       "card": env_int("BILYON_CARDS_FEE_BPS", 350)},
    # What it costs to fill your own wallet from outside, on top of the amount
    "TOPUP_FEE_BPS": {"telebirr": env_int("BILYON_TELEBIRR_TOPUP_FEE_BPS", 0), "mpesa": env_int("BILYON_MPESA_TOPUP_FEE_BPS", 0),
                      "card": env_int("BILYON_CARDS_TOPUP_FEE_BPS", 250)},
    "TELEBIRR": {
        "API_URL": env_str("TELEBIRR_API_URL"), "WEB_URL": env_str("TELEBIRR_WEB_URL"),
        "FABRIC_APP_ID": env_str("TELEBIRR_FABRIC_APP_ID"), "APP_SECRET": env_str("TELEBIRR_APP_SECRET"),
        "APP_ID": env_str("TELEBIRR_APP_ID"), "MERCHANT_CODE": env_str("TELEBIRR_MERCHANT_CODE"),
        "PRIVATE_KEY": env_str("TELEBIRR_PRIVATE_KEY_PEM").replace("\\n", "\n"), "CA_FILE": env_str("TELEBIRR_CA_FILE"),
    },
    "MPESA": {
        "API_URL": env_str("MPESA_API_URL", "https://api.safaricom.et"), "CONSUMER_KEY": env_str("MPESA_CONSUMER_KEY"),
        "CONSUMER_SECRET": env_str("MPESA_CONSUMER_SECRET"), "SHORT_CODE": env_str("MPESA_SHORT_CODE"),
        "PASS_KEY": env_str("MPESA_PASS_KEY"),
    },
    "CARDS": {
        "GATEWAY_URL": env_str("CARDS_GATEWAY_URL"), "MERCHANT_ID": env_str("CARDS_MERCHANT_ID"),
        "PASSWORD": env_str("CARDS_PASSWORD"), "VERSION": env_str("CARDS_API_VERSION", "100"),
    },
    # Payments a business charges later: how long the customer's money may stay set aside
    "CAPTURE_DAYS": env_int("BILYON_CAPTURE_DAYS", 7),
    # Ethiopia's national QR (NBE): your IPS ET identifiers, once you are connected. Codes work without them inside Bilyon.
    "ETHQR_GUID": env_str("BILYON_ETHQR_GUID"),
    "ETHQR_BIC": env_str("BILYON_ETHQR_BIC"),
    "BULK_PAYOUT_MAX_ITEMS": env_int("BILYON_BULK_PAYOUT_MAX_ITEMS", 500),
    # Merchant platform
    "MERCHANT_FEE_BPS": env_int("BILYON_MERCHANT_FEE_BPS", 150),
    "CHECKOUT_TTL_SECONDS": env_int("BILYON_CHECKOUT_TTL_SECONDS", 1800),
    "CHECKOUT_BASE_URL": env_str("BILYON_CHECKOUT_BASE_URL", f"{PUBLIC_URL}/checkout"),
    "WEBHOOK_TIMEOUT_SECONDS": env_float("BILYON_WEBHOOK_TIMEOUT_SECONDS", 10.0),
    "WEBHOOK_ALLOW_PRIVATE": env_bool("BILYON_WEBHOOK_ALLOW_PRIVATE", True),  # forced off in production
}
