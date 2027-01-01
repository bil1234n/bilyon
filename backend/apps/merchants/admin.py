from django.contrib import admin

from apps.merchants.models import ApiKey, Merchant, Payment, Refund, WebhookDelivery, WebhookEndpoint, WebhookEvent


@admin.register(Merchant)
class MerchantAdmin(admin.ModelAdmin):
    list_display = ("name", "short_code", "owner", "category", "fee_bps", "status", "created_at")
    list_filter = ("status", "category")
    search_fields = ("name", "short_code", "owner__handle")


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("ref_id", "merchant", "tx_ref", "amount", "currency", "status", "channel", "created_at")
    list_filter = ("status", "channel", "currency")
    search_fields = ("ref_id", "tx_ref", "merchant__name", "customer__handle", "customer_phone")
    readonly_fields = [f.name for f in Payment._meta.fields]


@admin.register(Refund)
class RefundAdmin(admin.ModelAdmin):
    list_display = ("payment", "amount", "reason", "created_at")
    readonly_fields = [f.name for f in Refund._meta.fields]


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ("merchant", "kind", "prefix", "last4", "created_at", "last_used_at", "revoked_at")
    readonly_fields = ("key_hash",)


admin.site.register(WebhookEndpoint)
admin.site.register(WebhookEvent)


@admin.register(WebhookDelivery)
class WebhookDeliveryAdmin(admin.ModelAdmin):
    list_display = ("event", "kind", "url", "status", "attempts", "last_status_code", "next_attempt_at")
    list_filter = ("status", "kind")
