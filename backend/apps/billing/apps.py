from django.apps import AppConfig


class BillingConfig(AppConfig):
    name = "apps.billing"
    verbose_name = "Payment links, invoices & subscriptions"

    def ready(self) -> None:
        from apps.billing import receivers  # noqa: F401  (connects payment signals)
