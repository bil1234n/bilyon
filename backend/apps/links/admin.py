from django.contrib import admin

from apps.links.models import PaymentLink


@admin.register(PaymentLink)
class PaymentLinkAdmin(admin.ModelAdmin):
    list_display = ("id", "creator", "amount", "currency", "status", "expires_at", "claimed_by")
    list_filter = ("status", "currency")
    exclude = ("secret_hash",)
    readonly_fields = [f.name for f in PaymentLink._meta.fields if f.name != "secret_hash"]
