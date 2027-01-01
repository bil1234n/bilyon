from __future__ import annotations

import uuid

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.services import get_user_by_handle
from apps.core.stepup import confirmation, needs_step_up
from apps.events.publisher import to_group
from apps.gestures import services


class GestureSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["FLICK", "GRAB"])
    amount = serializers.IntegerField(min_value=1)
    currency = serializers.CharField(max_length=3)
    receiver_handle = serializers.CharField(max_length=40, help_text="Who it's for: nobody else can catch it")


class GesturesView(APIView):
    @extend_schema(request=GestureSerializer, summary="Get ready to throw money to somebody", description=(
        "Returns the WebSocket path of the room. When `confirm` isn't null, the payer confirms its `intent` first, so the "
        "throw itself is instant. The person named is told as soon as the payer's phone joins the room."))
    def post(self, request: Request) -> Response:
        s = GestureSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        receiver = get_user_by_handle(d["receiver_handle"])
        gs = services.create_session(request.user, d["kind"], d["amount"], d["currency"], receiver.id)
        ask = needs_step_up(request.user, gs.amount, gs.currency)
        return Response({"id": str(gs.id), "state": gs.state, "ws_path": f"/v1/ws/gestures/{gs.id}",
                         "confirm": confirmation(request.user, gs.amount, services.gesture_intent(
                             gs.id, gs.amount, gs.currency), gs.currency) if ask else None}, status=201)


class IncomingView(APIView):
    @extend_schema(summary="Money being thrown to me right now")
    def get(self, request: Request) -> Response:
        return Response({"items": services.incoming(request.user.id)})


class DeclineView(APIView):
    @extend_schema(request=None, summary="Not now: tell the payer I'm not catching it")
    def post(self, request: Request, session_id: uuid.UUID) -> Response:
        for ev in services.decline(session_id, request.user.id):
            to_group(f"gesture.{session_id}", {"type": "gesture.event", "event": ev})
        return Response({"declined": True})
