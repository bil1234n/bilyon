"""Domain errors and the single API error envelope: {"error": {"code", "message", "detail"?}}."""
from __future__ import annotations

import logging
from typing import Any

from django.core.exceptions import PermissionDenied
from django.http import Http404
from rest_framework import exceptions as drf
from rest_framework.response import Response

log = logging.getLogger("bilyon.errors")


class BilyonError(Exception):
    status_code = 400
    code = "BAD_REQUEST"

    def __init__(self, message: str = "", *, code: str | None = None, status_code: int | None = None,
                 detail: dict[str, Any] | None = None) -> None:
        super().__init__(message or self.code)
        self.message = message or self.code
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.detail = detail or {}


class NotFound(BilyonError):
    status_code, code = 404, "NOT_FOUND"


class Unauthorized(BilyonError):
    status_code, code = 401, "UNAUTHORIZED"


class Forbidden(BilyonError):
    status_code, code = 403, "FORBIDDEN"


class Conflict(BilyonError):
    status_code, code = 409, "CONFLICT"


class Gone(BilyonError):
    status_code, code = 410, "GONE"


class InsufficientFunds(BilyonError):
    status_code, code = 422, "INSUFFICIENT_FUNDS"


class StepUpRequired(BilyonError):
    status_code, code = 401, "STEP_UP_REQUIRED"


def error_response(status: int, code: str, message: str, detail: Any = None) -> Response:
    body: dict[str, Any] = {"code": code, "message": message}
    if detail:
        body["detail"] = detail
    return Response({"error": body}, status=status)


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    if getattr(exc, "case", None) is not None:  # fraud block: record the case now that the payment rolled back
        from apps.risk.services import record_block

        record_block(exc)  # type: ignore[arg-type]
    if isinstance(exc, BilyonError):
        return error_response(exc.status_code, exc.code, exc.message, exc.detail)
    if isinstance(exc, drf.ValidationError):
        return error_response(400, "VALIDATION_ERROR", "Request validation failed", exc.detail)
    if isinstance(exc, (drf.NotAuthenticated, drf.AuthenticationFailed)):
        code = getattr(exc, "bilyon_code", "UNAUTHORIZED")
        return error_response(401, code, str(exc.detail), getattr(exc, "bilyon_detail", None))
    if isinstance(exc, drf.Throttled):
        resp = error_response(429, "RATE_LIMITED", "Too many requests", {"retry_after": exc.wait})
        if exc.wait:
            resp["Retry-After"] = str(int(exc.wait))
        return resp
    if isinstance(exc, (Http404, drf.NotFound)):
        return error_response(404, "NOT_FOUND", "Not found")
    if isinstance(exc, (PermissionDenied, drf.PermissionDenied)):
        return error_response(403, "FORBIDDEN", "Forbidden")
    if isinstance(exc, drf.APIException):
        from rest_framework.views import exception_handler as drf_default_handler  # lazy: avoids an import cycle

        resp = drf_default_handler(exc, context)
        return error_response(exc.status_code, str(exc.default_code).upper(), str(exc.detail)) if resp else None
    log.exception("Unhandled error", exc_info=exc)
    return error_response(500, "INTERNAL", "Internal server error")
