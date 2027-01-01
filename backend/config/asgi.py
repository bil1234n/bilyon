"""ASGI entrypoint: HTTP via Django, WebSockets via Channels (gesture rooms)."""
import os
from typing import Any

from django.core.asgi import get_asgi_application

from config.which import settings_module

os.environ.setdefault("DJANGO_SETTINGS_MODULE", settings_module())
os.environ.setdefault("BILYON_SERVING", "1")  # settings/base.py: this is the server, not a command
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402

from apps.core import background  # noqa: E402
from apps.gestures.routing import websocket_urlpatterns  # noqa: E402

router = ProtocolTypeRouter({
    "http": django_asgi_app,
    # Auth happens inside the consumer with a one-time ticket (see apps.core.authentication), so a cross-site page
    # can't open a socket even without an Origin check; native apps send no Origin header.
    "websocket": URLRouter(websocket_urlpatterns),
})


async def application(scope: dict[str, Any], receive: Any, send: Any) -> None:
    await router(scope, receive, send)
    if scope["type"] == "http":
        await background.finish()  # the answer is already out; nobody waits for this
