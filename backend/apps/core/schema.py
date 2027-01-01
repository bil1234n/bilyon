"""OpenAPI generation tweaks for drf-spectacular."""
from __future__ import annotations

from typing import Any

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.openapi import AutoSchema
from drf_spectacular.types import OpenApiTypes


class BilyonAutoSchema(AutoSchema):
    """Views declare request bodies with @extend_schema; responses default to a JSON object envelope."""

    def _get_serializer(self) -> Any:
        return getattr(self.view, "serializer_class", None)

    def get_response_serializers(self) -> Any:
        return super().get_response_serializers() or OpenApiTypes.OBJECT


class BearerSessionScheme(OpenApiAuthenticationExtension):
    target_class = "apps.core.authentication.BearerSessionAuthentication"
    name = "BearerSession"

    def get_security_definition(self, auto_schema: Any) -> dict[str, str]:
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT",
                "description": "Session token from /v1/auth/register/verify or /v1/auth/login/verify"}
