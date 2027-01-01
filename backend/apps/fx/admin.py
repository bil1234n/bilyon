from django.contrib import admin

from apps.fx.models import FxQuote


@admin.register(FxQuote)
class FxQuoteAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "sell_currency", "buy_currency", "sell_amount", "buy_amount", "status", "expires_at")
    list_filter = ("status", "sell_currency", "buy_currency")
    readonly_fields = [f.name for f in FxQuote._meta.fields]
