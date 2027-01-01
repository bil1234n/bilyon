"""Notification inbox and statements API."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.core.crypto import tokens
from apps.core.errors import BilyonError
from apps.notifications import services, statements
from apps.notifications.models import Notification


class ReadSerializer(serializers.Serializer):
    ids = serializers.ListField(child=serializers.UUIDField(), required=False, default=list)


class StatementSerializer(serializers.Serializer):
    month = serializers.RegexField(r"^\d{4}-\d{2}$")
    currency = serializers.CharField(max_length=3, default="ETB")
    format = serializers.ChoiceField(choices=["pdf", "csv"], default="pdf")


class NotificationsView(APIView):
    @extend_schema(
        parameters=[OpenApiParameter("before", str), OpenApiParameter("unread", bool)],
        summary="My notification inbox",
        operation_id="notifications_list",
    )
    def get(self, request: Request) -> Response:
        q = Notification.objects.filter(user=request.user)
        if request.query_params.get("unread") in ("1", "true"):
            q = q.filter(read_at__isnull=True)
        if before := request.query_params.get("before"):
            pivot = (
                Notification.objects.filter(user=request.user, id=before).values_list("created_at", flat=True).first()
            )
            if pivot:
                q = q.filter(created_at__lt=pivot)
        rows = list(q.order_by("-created_at")[:50])
        return Response(
            {
                "items": [services.out(n) for n in rows],
                "unread": Notification.objects.filter(user=request.user, read_at__isnull=True).count(),
                "next_before": str(rows[-1].id) if len(rows) == 50 else None,
            }
        )


class NotificationsReadView(APIView):
    @extend_schema(
        request=ReadSerializer,
        summary="Mark notifications read (all when ids is empty)",
        operation_id="notifications_read",
    )
    def post(self, request: Request) -> Response:
        s = ReadSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return Response({"marked": services.mark_read(request.user, s.validated_data["ids"] or None)})


class StatementsView(APIView):
    @extend_schema(
        request=StatementSerializer,
        summary="Get a 5-minute download link for a monthly statement",
        operation_id="statements_create",
    )
    def post(self, request: Request) -> Response:
        s = StatementSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d: dict[str, Any] = dict(s.validated_data)
        statements.build(request.user, d["month"], d["currency"].upper())  # validate before handing out a link
        t = tokens.issue(
            "statement",
            {"sub": str(request.user.id), "m": d["month"], "c": d["currency"].upper(), "f": d["format"]},
            300,
        )
        return Response({"url": request.build_absolute_uri(f"/v1/statements/download?token={t}"), "expires_in": 300})


def statement_download(request: HttpRequest) -> HttpResponse:
    try:
        c = tokens.decode(request.GET.get("token", ""), typ="statement")
        user = User.objects.get(id=c["sub"])
        st = statements.build(user, c["m"], c["c"])
    except (BilyonError, User.DoesNotExist, KeyError):
        return HttpResponse(
            "This statement link has expired. Request a new one in the app.", status=410, content_type="text/plain"
        )
    name = f"bilyon-statement-{c['m']}-{c['c']}"
    if c["f"] == "csv":
        resp = HttpResponse(statements.to_csv(st), content_type="text/csv")
        resp["Content-Disposition"] = f'attachment; filename="{name}.csv"'
    else:
        resp = HttpResponse(statements.to_pdf(st), content_type="application/pdf")
        resp["Content-Disposition"] = f'inline; filename="{name}.pdf"'
    resp["Cache-Control"] = "no-store"
    return resp
