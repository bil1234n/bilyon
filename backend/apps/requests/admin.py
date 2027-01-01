from django.contrib import admin

from apps.requests.models import PaymentRequest


@admin.register(PaymentRequest)
class PaymentRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "requester", "payer", "amount", "currency", "status", "created_at", "expires_at")
    list_filter = ("status", "currency")
    search_fields = ("requester__handle", "payer__handle", "memo")
    readonly_fields = [f.name for f in PaymentRequest._meta.fields]
