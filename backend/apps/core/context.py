"""What every page may know."""
from __future__ import annotations

from typing import Any

from django.conf import settings
from django.http import HttpRequest


def site(request: HttpRequest) -> dict[str, Any]:
    return {"test_system": settings.BILYON["TEST_SYSTEM"]}
