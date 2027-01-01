"""Which settings to use when DJANGO_SETTINGS_MODULE isn't set."""
import os


def settings_module() -> str:
    """On a host like Vercel everybody can reach the server, so it must never fall back to development settings: they
    show error details to strangers and make up their own secrets."""
    return "config.settings.online" if os.environ.get("VERCEL") else "config.settings.development"
