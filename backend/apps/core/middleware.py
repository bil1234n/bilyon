"""Request correlation id + structured access log."""
from __future__ import annotations

import contextvars
import logging
import re
import secrets
import time
import uuid
from collections.abc import Callable

from django.conf import settings
from django.db import connection
from django.http import HttpRequest, HttpResponse, JsonResponse

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
# Lets a single-use confirmation accept a retry of the same request (see apps.core.stepup).
idempotency_key_var: contextvars.ContextVar[str] = contextvars.ContextVar("idempotency_key", default="")
_VALID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
access_log = logging.getLogger("bilyon.access")


class RequestIdLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class RequestIdMiddleware:
    """Honours a well-formed inbound X-Request-ID (from the edge proxy) or mints one; echoes it back."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        incoming = request.headers.get("X-Request-ID", "")
        rid = incoming if _VALID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(rid)
        idem = idempotency_key_var.set(request.headers.get("Idempotency-Key", "")[:100])
        try:
            response = self.get_response(request)
        finally:
            request_id_var.reset(token)
            idempotency_key_var.reset(idem)
        response["X-Request-ID"] = rid
        return response


class HealthMiddleware:
    """Answers /healthz and /readyz before host checks and https redirects: containers and load balancers ask over plain
    http, by IP address."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.path == "/healthz":
            return JsonResponse({"status": "ok"})
        if request.path == "/readyz":
            ok = _database_answers()
            return JsonResponse({"status": "ok" if ok else "unavailable"}, status=200 if ok else 503)
        return self.get_response(request)


def _database_answers() -> bool:
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
        return True
    except Exception:  # noqa: BLE001 - whatever is wrong with it, the answer is no
        return False


class AccessLogMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        start = time.perf_counter()
        response = self.get_response(request)
        access_log.info("%s %s %s %.1fms", request.method, request.path, response.status_code,
                        (time.perf_counter() - start) * 1000)
        return response


class SecurityHeadersMiddleware:
    """Headers for every HTML page we serve (dashboard, ops console, hosted checkout, web app).

    The policy allows only our own scripts and styles; `script-src` has no 'unsafe-inline', so injected markup can't
    run. Pages that must be framed (the embedded checkout) set `response.frame_ancestors` themselves."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request.csp_nonce = secrets.token_urlsafe(16)  # type: ignore[attr-defined]
        response = self.get_response(request)
        response.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.setdefault("Permissions-Policy", "geolocation=(), microphone=(), payment=(), usb=(), camera=(self)")
        response.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.setdefault("X-Content-Type-Options", "nosniff")
        if settings.BILYON["TEST_SYSTEM"]:
            response.setdefault("X-Robots-Tag", "noindex, nofollow")  # nobody should find a pretend bank by searching
        if response.get("Content-Type", "").startswith("text/html") and "Content-Security-Policy" not in response:
            frame = getattr(response, "frame_ancestors", "'none'")
            connect = getattr(response, "csp_connect", "'self'")
            forms = getattr(response, "csp_form_action", "'self'")
            response["Content-Security-Policy"] = "; ".join([
                "default-src 'self'", f"script-src 'self' 'nonce-{request.csp_nonce}'",  # type: ignore[attr-defined]
                "style-src 'self' 'unsafe-inline'", "img-src 'self' data: blob:", "font-src 'self' data:",
                f"connect-src {connect}", "object-src 'none'", "base-uri 'none'",
                f"form-action {forms}", f"frame-ancestors {frame}"])
        if request.path.startswith(("/v1/", "/dashboard", "/ops")):
            response.setdefault("Cache-Control", "no-store")
        return response
