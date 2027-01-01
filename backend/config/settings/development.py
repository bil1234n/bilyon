"""Local development: DEBUG on, throwaway secrets if none are configured (with a loud warning)."""
from apps.core.env import env_int, env_list
from apps.core.secrets import ensure_dev_secrets

from .base import *  # noqa: F401,F403
from .base import BILYON, REST_FRAMEWORK

DEBUG = True
ENVIRONMENT = "development"
# `npm run web` serves the app from its own port while you work on it
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:8081,http://127.0.0.1:8081")
REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] = [
    "rest_framework.renderers.JSONRenderer",
    "rest_framework.renderers.BrowsableAPIRenderer",
]
BILYON["PAYOUT_NEW_ACCOUNT_HOLD_HOURS"] = env_int("BILYON_PAYOUT_NEW_ACCOUNT_HOLD_HOURS", 0)  # try payouts at once
BILYON["WEB_APP"] = True
BILYON["RP_ORIGINS"] = [*BILYON["RP_ORIGINS"], BILYON["PUBLIC_URL"], "http://localhost:8000"]  # passkeys at /app/
SECRET_KEY = ensure_dev_secrets(BILYON, globals().get("SECRET_KEY", ""))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
