from __future__ import annotations

from django.conf import settings
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.throttle import hit
from apps.social import services


class DirectoryView(APIView):
    """Signed-in people only, and counted: a public directory is a shopping list for scammers."""

    @extend_schema(parameters=[OpenApiParameter("platform", str, required=False,
                                                enum=["bilyon", "x", "instagram", "tiktok", "github", "telegram"])],
                   summary="Resolve an @handle to its owner's public keys")
    def get(self, request: Request, handle: str) -> Response:
        hit(f"directory:{request.user.id}", settings.BILYON["LOOKUPS_PER_HOUR"], 3600,
            "You've looked up a lot of people. Try again in an hour.")
        return Response(services.resolve(handle, request.query_params.get("platform")))


class PhoneLookupSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=24)


class PhoneLookupView(APIView):
    @extend_schema(request=PhoneLookupSerializer, summary="Whose number is this? Shows the name before you send money")
    def post(self, request: Request) -> Response:
        s = PhoneLookupSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        hit(f"phonebook:{request.user.id}", settings.BILYON["PHONE_LOOKUPS_PER_DAY"], 86400,
            "You've looked up a lot of numbers today. Try again tomorrow.")
        return Response(services.by_phone(s.validated_data["phone"]))


class LinkStartSerializer(serializers.Serializer):
    platform = serializers.CharField(max_length=16)
    handle = serializers.CharField(max_length=65)


class LinkVerifySerializer(LinkStartSerializer):
    proof_url = serializers.URLField(max_length=500)


class SocialLinksView(APIView):
    @extend_schema(request=LinkStartSerializer, summary="Claim an external social handle (returns a challenge)")
    def post(self, request: Request) -> Response:
        s = LinkStartSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        link = services.start_link(request.user, s.validated_data["platform"], s.validated_data["handle"])
        return Response({"platform": link.platform, "handle": link.platform_handle, "challenge": link.challenge,
                         "instructions": f"Post or add to your {link.platform} bio exactly: {link.challenge}"},
                        status=201)


class SocialLinkVerifyView(APIView):
    @extend_schema(request=LinkVerifySerializer, summary="Prove ownership by pointing at the published challenge")
    def post(self, request: Request) -> Response:
        s = LinkVerifySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        link = services.verify_link(request.user, d["platform"], d["handle"], d["proof_url"])
        return Response({"platform": link.platform, "handle": link.platform_handle, "verified": True})
