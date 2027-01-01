"""A test system on the internet, for example on Vercel with a Neon database: locked like production, but all its money
is pretend, and every page says so. Real money needs config.settings.production, a licence and signed contracts.

No SMS goes out from here. Whoever signs in needs the test code (BILYON_TEST_CODE), which only the owner and the people
he gave it to know. Without it nobody can open an account or get into one, demo accounts included.
"""
import os
import re

# On Vercel these follow from where we are. Anything set by hand wins.
_host = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "")
if os.environ.get("VERCEL") and _host:
    os.environ.setdefault("BILYON_PUBLIC_URL", f"https://{_host}")
    os.environ.setdefault("DJANGO_ALLOWED_HOSTS", ",".join(filter(None, [
        _host, os.environ.get("VERCEL_URL"), os.environ.get("VERCEL_BRANCH_URL")])))
    os.environ.setdefault("BILYON_RP_ID", _host)
    os.environ.setdefault("BILYON_RP_ORIGINS", f"https://{_host}")
    os.environ.setdefault("TRUSTED_PROXY_COUNT", "1")  # Vercel replaces X-Forwarded-For, so it can't be faked
    os.environ.setdefault("BILYON_HOUSEKEEPING", "traffic")
if not (os.environ.get("REDIS_URL") or os.environ.get("KV_URL")):
    os.environ.setdefault("BILYON_SHARED_STATE", "postgres")

from django.core.exceptions import ImproperlyConfigured  # noqa: E402

from apps.core.env import env_int  # noqa: E402

from .hardened import *  # noqa: E402,F401,F403
from .hardened import BILYON  # noqa: E402

ENVIRONMENT = "online-test"
if not BILYON["SMS_WEBHOOK_URL"] and not BILYON["TEST_CODE"]:
    raise ImproperlyConfigured("Set BILYON_TEST_CODE: six digits that people type instead of an SMS code")
if BILYON["TEST_CODE"] and (not re.fullmatch(r"\d{6}", BILYON["TEST_CODE"]) or len(set(BILYON["TEST_CODE"])) < 4):
    raise ImproperlyConfigured("BILYON_TEST_CODE must be six digits, at least four of them different")
if any(v == "live" for v in BILYON["METHODS"].values()) or "http" in (BILYON["PAYOUT_PROVIDER"], BILYON["BILLS_PROVIDER"]):
    raise ImproperlyConfigured("This is a test system: it can't be connected to real money. Use config.settings.production")
BILYON["TEST_SYSTEM"] = True
BILYON["WEB_APP"] = True  # the app in a browser, at /app/
BILYON["SANDBOX_OTP"] = False  # never show a code to whoever asks for one
BILYON["SANDBOX_DEPOSITS"] = True
BILYON["PAYOUT_NEW_ACCOUNT_HOLD_HOURS"] = env_int("BILYON_PAYOUT_NEW_ACCOUNT_HOLD_HOURS", 0)  # try payouts at once
