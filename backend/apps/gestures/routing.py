from django.urls import path

from apps.events.consumers import UserEventsConsumer
from apps.gestures.consumers import GestureConsumer

websocket_urlpatterns = [
    path("v1/ws/gestures/<uuid:session_id>", GestureConsumer.as_asgi()),
    path("v1/ws/events", UserEventsConsumer.as_asgi()),
]
