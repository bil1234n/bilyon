"""Test settings: fast hashing, in-memory channel layer, short gesture timers, no throttling."""
from apps.core.secrets import ensure_dev_secrets

from .base import *  # noqa: F401,F403
from .base import BILYON, REST_FRAMEWORK

ENVIRONMENT = "test"
DEBUG = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher", "apps.accounts.pins.PinArgon2Hasher"]
CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
REST_FRAMEWORK["DEFAULT_THROTTLE_CLASSES"] = []
BILYON.update({
    "GESTURE_RECONNECT_GRACE_SECONDS": 0.4,
    "GESTURE_FLIGHT_TIMEOUT_SECONDS": 1.5,
    "STEP_UP_THRESHOLD_MINOR": 50_000,
    "SANDBOX_DEPOSITS": True,
    "RUN_INLINE": True,  # background jobs run at once, so tests see their effect
    "PIN_HASHER": "md5",  # Argon2id itself is covered by test_security.py
    "OTP_MAX_PER_IP_HOUR": 10_000,
    "PAYOUT_NEW_ACCOUNT_HOLD_HOURS": 0,  # the hold has its own test
})
SECRET_KEY = ensure_dev_secrets(BILYON, globals().get("SECRET_KEY", ""), quiet=True)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
