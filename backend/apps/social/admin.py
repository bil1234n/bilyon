from django.contrib import admin

from apps.social.models import SocialLink


@admin.register(SocialLink)
class SocialLinkAdmin(admin.ModelAdmin):
    list_display = ("platform", "platform_handle", "user", "verified_at")
    list_filter = ("platform",)
    search_fields = ("platform_handle", "user__handle")
    readonly_fields = ("challenge", "proof_url", "verified_at", "created_at")
