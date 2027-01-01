"""Production, with real money: refuses to start unless it is safe to. Everything pretend is off, and what isn't
connected yet stays off instead of pretending."""
import os

from django.core.exceptions import ImproperlyConfigured

from apps.core.env import env_bool

from .hardened import *  # noqa: F401,F403
from .hardened import BILYON

ENVIRONMENT = "production"

if "TRUSTED_PROXY_COUNT" not in os.environ:
    raise ImproperlyConfigured("Set TRUSTED_PROXY_COUNT (how many proxies/load balancers are in front; usually 1). "
                               "Guessing wrong lets callers fake their address and dodge rate limits.")
if BILYON["TEST_CODE"]:
    raise ImproperlyConfigured("BILYON_TEST_CODE opens every account of a test system. Remove it in production.")
BILYON["SANDBOX_DEPOSITS"] = False  # simulated funding rail is never available in production
BILYON["SANDBOX_OTP"] = False  # one-time codes only ever travel by SMS
BILYON["REQUIRE_HARDWARE_KEYS"] = env_bool("BILYON_REQUIRE_HARDWARE_KEYS", True)
BILYON["STAFF_REQUIRE_2FA"] = env_bool("BILYON_STAFF_REQUIRE_2FA", True)
if BILYON["IDENTITY_PROVIDER"] == "sandbox":
    BILYON["IDENTITY_PROVIDER"] = ""  # a pretend face check is worse than none: SMS codes only
elif BILYON["IDENTITY_PROVIDER"] == "fayda":
    _unset = [f"FAYDA_{k}" for k in ("CLIENT_ID", "PRIVATE_KEY", "ISSUER", "AUTHORIZE_URL", "TOKEN_URL", "JWKS_URL",
                                     "REDIRECT_URI") if not BILYON["FAYDA"][k]]
    if _unset:
        raise ImproperlyConfigured(f"BILYON_IDENTITY_PROVIDER=fayda also needs {', '.join(_unset)}")
for _method, _group in (("telebirr", "TELEBIRR"), ("mpesa", "MPESA"), ("card", "CARDS")):
    if BILYON["METHODS"][_method] == "sandbox":
        BILYON["METHODS"][_method] = "off"  # pretend money must never pay a real order (test mode still has the sandbox)
    elif BILYON["METHODS"][_method] == "live":
        _unset = [f"{_group}_{k}" for k, v in BILYON[_group].items() if not v and k != "CA_FILE"]
        if _unset:
            raise ImproperlyConfigured(f"{_method} is set to live but needs {', '.join(_unset)}")
for _name, _what in (("PAYOUT", "bank transfers"), ("BILLS", "bills")):
    if BILYON[f"{_name}_PROVIDER"] == "sandbox":
        BILYON[f"{_name}_PROVIDER"] = "off"  # or people would pay and nobody would get it
    elif BILYON[f"{_name}_PROVIDER"] == "http":
        _unset = [f"BILYON_{_name}_API_{k}" for k in ("URL", "KEY", "SECRET") if not BILYON[f"{_name}_API_{k}"]]
        if _unset:
            raise ImproperlyConfigured(f"{_what} are switched on but need {', '.join(_unset)}")
if "BILYON_FX_RATES_JSON" not in os.environ:
    BILYON["FX_RATES"] = {BILYON["HOME_CURRENCY"]: 1}  # the example rates must never price real money
if not BILYON["SMS_WEBHOOK_URL"]:
    raise ImproperlyConfigured("BILYON_SMS_WEBHOOK_URL is required in production (SMS delivery of sign-in codes)")
