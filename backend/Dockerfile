# syntax=docker/dockerfile:1
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_SETTINGS_MODULE=config.settings.production
WORKDIR /app

# Exact versions with checksums: a package that was swapped or tampered with doesn't install.
COPY requirements.lock .
RUN pip install --require-hashes --no-deps -r requirements.lock

COPY . .
# Fingerprinted, compressed CSS, fonts and scripts. Uses the shared settings, so no real secret is needed to build.
RUN DJANGO_SETTINGS_MODULE=config.settings.base DJANGO_SECRET_KEY=only-for-this-step \
    python manage.py collectstatic --noinput -v0

# The app can't change its own code, and runs without root.
RUN useradd --system --uid 10001 --no-create-home bilyon
USER bilyon
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=2)"]
# The caller's address comes from X-Forwarded-For by our own rules (TRUSTED_PROXY_COUNT), so uvicorn leaves it alone.
CMD ["uvicorn", "config.asgi:application", "--host", "0.0.0.0", "--port", "8000", "--workers", "4", \
     "--no-proxy-headers", "--no-server-header", "--ws-max-size", "65536", "--timeout-graceful-shutdown", "20"]
