from django.contrib import admin, messages

from apps.offline.models import Device, OfflineAllowance, OfflineAuditLog, OfflineToken


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "kid", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("kid", "user__handle")
    readonly_fields = ("id", "user", "kid", "created_at")
    fields = ("id", "user", "name", "kid", "status", "created_at")
    actions = ["unfreeze"]

    @admin.action(description="Unfreeze selected devices (after a fraud review)")
    def unfreeze(self, request, queryset):  # type: ignore[no-untyped-def]
        n = queryset.filter(status=Device.Status.FROZEN).update(status=Device.Status.ACTIVE)
        self.message_user(request, f"{n} device(s) unfrozen", messages.SUCCESS)


@admin.register(OfflineAllowance)
class OfflineAllowanceAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "currency", "cap_amount", "spent_amount", "status", "expires_at")
    list_filter = ("status", "currency")
    readonly_fields = [f.name for f in OfflineAllowance._meta.fields]


@admin.register(OfflineToken)
class OfflineTokenAdmin(admin.ModelAdmin):
    list_display = ("token_hash", "allowance", "seq", "payee", "amount", "currency", "synced_at")
    exclude = ("raw", "nonce")
    readonly_fields = ("allowance", "seq", "payee", "amount", "currency", "token_hash", "issued_at", "synced_at",
                       "submitted_by", "entry")


@admin.register(OfflineAuditLog)
class OfflineAuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event", "device", "submitted_by", "token_hash")
    list_filter = ("event",)
    readonly_fields = [f.name for f in OfflineAuditLog._meta.fields]
