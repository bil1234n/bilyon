from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class SocialLink(models.Model):
    class Platform(models.TextChoices):
        X = "x"
        INSTAGRAM = "instagram"
        TIKTOK = "tiktok"
        GITHUB = "github"
        TELEGRAM = "telegram"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="social_links")
    platform = models.CharField(max_length=16, choices=Platform.choices)
    platform_handle = models.CharField(max_length=64)
    challenge = models.CharField(max_length=64)
    proof_url = models.URLField(max_length=500, null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "social_links"
        constraints = [
            models.UniqueConstraint(fields=["platform", "platform_handle"], name="uq_social_platform_handle")]

    def __str__(self) -> str:
        return f"{self.platform}:@{self.platform_handle}"
