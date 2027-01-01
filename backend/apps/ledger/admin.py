"""The ledger is read-only in the admin: money only moves through services that post balanced entries."""
from django.contrib import admin

from apps.ledger.models import Account, JournalEntry, Posting


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request) -> bool:  # type: ignore[no-untyped-def]
        return False

    def has_change_permission(self, request, obj=None) -> bool:  # type: ignore[no-untyped-def]
        return False

    def has_delete_permission(self, request, obj=None) -> bool:  # type: ignore[no-untyped-def]
        return False


@admin.register(Account)
class AccountAdmin(ReadOnlyAdmin):
    list_display = ("kind", "currency", "owner", "balance", "allow_negative", "created_at")
    list_filter = ("kind", "currency")
    search_fields = ("owner__handle", "id")


class PostingInline(admin.TabularInline):
    model = Posting
    extra = 0
    can_delete = False
    readonly_fields = ("account", "amount", "currency")

    def has_add_permission(self, request, obj=None) -> bool:  # type: ignore[no-untyped-def]
        return False


@admin.register(JournalEntry)
class JournalEntryAdmin(ReadOnlyAdmin):
    list_display = ("id", "kind", "created_at", "idempotency_key")
    list_filter = ("kind",)
    search_fields = ("id", "idempotency_key")
    date_hierarchy = "created_at"
    inlines = [PostingInline]
