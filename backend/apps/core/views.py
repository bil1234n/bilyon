from __future__ import annotations

import time

from django.conf import settings
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView


class ServerTimeView(APIView):
    """Clients estimate clock offset NTP-style: offset = server_ms - (t0 + t1) / 2."""

    authentication_classes: list = []
    permission_classes = [AllowAny]
    throttle_classes: list = []

    @extend_schema(responses=inline_serializer("ServerTime", {
        "server_ms": serializers.IntegerField(),
        "test_system": serializers.BooleanField(help_text="An online test system: everything works, but no money is real")}))
    def get(self, request: Request) -> Response:
        return Response({"server_ms": int(time.time() * 1000), "test_system": settings.BILYON["TEST_SYSTEM"]})
