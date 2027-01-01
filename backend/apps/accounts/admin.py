from django.contrib import admin

from apps.accounts.models import AuthChallenge, SecurityEvent, User, WebAuthnCredential


class CredentialInline(admin.TabularInline):
    model = WebAuthnCredential
    extra = 0
    fields = ("aaguid", "sign_count", "backed_up", "created_at", "last_used_at")
    readonly_fields = fields
    can_delete = True


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("handle", "display_name", "is_active", "is_staff", "created_at")
    list_filter = ("is_active", "is_staff")
    search_fields = ("handle", "display_name", "id")
    readonly_fields = ("id", "created_at", "last_login")
    fields = ("id", "handle", "display_name", "is_active", "is_staff", "is_superuser", "groups", "created_at",
              "last_login")
    inlines = [CredentialInline]


@admin.register(AuthChallenge)
class AuthChallengeAdmin(admin.ModelAdmin):
    list_display = ("id", "purpose", "user", "expires_at", "consumed_at")
    list_filter = ("purpose",)
    readonly_fields = [f.name for f in AuthChallenge._meta.fields]

    def has_add_permission(self, request) -> bool:  # type: ignore[no-untyped-def]
        return False


@admin.register(SecurityEvent)
class SecurityEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "kind", "ip")
    list_filter = ("kind",)
    search_fields = ("user__handle", "ip")
    readonly_fields = [f.name for f in SecurityEvent._meta.fields]
