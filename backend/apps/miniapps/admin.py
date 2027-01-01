from django.contrib import admin

from apps.miniapps.models import MiniApp, MiniAppIntent


@admin.register(MiniApp)
class MiniAppAdmin(admin.ModelAdmin):
    list_display = ("name", "owner", "is_active", "created_at")
    list_filter = ("is_active",)
    exclude = ("public_key",)


@admin.register(MiniAppIntent)
class MiniAppIntentAdmin(admin.ModelAdmin):
    list_display = ("id", "app", "external_ref", "amount", "currency", "status", "payer", "expires_at")
    list_filter = ("status",)
    readonly_fields = [f.name for f in MiniAppIntent._meta.fields]
