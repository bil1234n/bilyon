from django.contrib import admin

from apps.split.models import SplitGroup, SplitMember


class MemberInline(admin.TabularInline):
    model = SplitMember
    extra = 0
    readonly_fields = ("user", "event_ts_ms", "geohash", "share_amount", "paid_entry")


@admin.register(SplitGroup)
class SplitGroupAdmin(admin.ModelAdmin):
    list_display = ("id", "geohash", "status", "payer", "total_amount", "currency", "created_at")
    list_filter = ("status",)
    inlines = [MemberInline]
