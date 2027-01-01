from django.contrib import admin

from apps.core.models import IdempotencyRecord


@admin.register(IdempotencyRecord)
class IdempotencyRecordAdmin(admin.ModelAdmin):
    list_display = ("user", "scope", "key", "status_code", "created_at")
    list_filter = ("scope",)
    readonly_fields = [f.name for f in IdempotencyRecord._meta.fields]
