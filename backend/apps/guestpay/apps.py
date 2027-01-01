from django.apps import AppConfig


class GuestPayConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.guestpay"
    verbose_name = "Paying on somebody else's phone"
