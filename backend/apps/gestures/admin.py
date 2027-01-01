from django.contrib import admin

from apps.gestures.models import GestureEvent, GestureSession


class EventInline(admin.TabularInline):
    model = GestureEvent
    extra = 0
    can_delete = False
    readonly_fields = ("seq", "state", "by", "payload", "server_ts")


@admin.register(GestureSession)
class GestureSessionAdmin(admin.ModelAdmin):
    list_display = ("id", "kind", "thrower", "receiver", "amount", "currency", "state", "abort_reason", "created_at")
    list_filter = ("kind", "state")
    readonly_fields = [f.name for f in GestureSession._meta.fields]
    inlines = [EventInline]
