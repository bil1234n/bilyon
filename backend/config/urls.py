from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerSplitView

from apps.billing.views import invoice_page, link_page
from apps.core import housekeeping, webapp
from apps.core.views import ServerTimeView
from apps.guestpay.views import identity_return
from apps.merchants.hosted import checkout_page, embed_script
from apps.methods.views import PayWithView, TopUpsView, TopUpView

admin.site.site_header = "Bilyon operations"
admin.site.site_title = "Bilyon"

v1 = [
    path("time", ServerTimeView.as_view()),
    path("", include("apps.accounts.urls")),
    path("", include("apps.ledger.urls")),
    path("", include("apps.fx.urls")),
    path("", include("apps.offline.urls")),
    path("", include("apps.social.urls")),
    path("", include("apps.links.urls")),
    path("", include("apps.gestures.urls")),
    path("", include("apps.split.urls")),
    path("", include("apps.miniapps.urls")),
    path("", include("apps.requests.urls")),
    path("", include("apps.merchants.urls")),
    path("", include("apps.billing.urls")),
    path("", include("apps.compliance.api_urls")),
    path("", include("apps.bills.urls")),
    path("", include("apps.notifications.urls")),
    path("", include("apps.disputes.urls")),
    path("", include("apps.settlements.urls")),
    path("", include("apps.agents.urls")),
    path("", include("apps.guestpay.urls")),
    path("public/checkout/<uuid:payment_id>/pay", PayWithView.as_view()),
    path("me/top-ups", TopUpsView.as_view()),
    path("me/top-ups/<uuid:attempt_id>", TopUpView.as_view()),
]

urlpatterns = [
    path("", webapp.start_page, name="start"),
    path("app/", webapp.app_file, {"name": "index.html"}, name="web-app"),
    path("app/duo", webapp.app_file, {"name": "duo.html"}, name="web-duo"),
    path("app/<path:name>", webapp.app_file),
    path("try/checkout", webapp.try_checkout, name="try-checkout"),
    path("try/order", webapp.try_order, name="try-order"),
    path("cron/housekeeping", housekeeping.cron, name="cron"),
    path("v1/", include(v1)),
    path("checkout/<uuid:payment_id>", checkout_page, name="checkout-page"),
    path("js/checkout.js", embed_script, name="checkout-js"),
    path("l/<str:slug>", link_page, name="link-page"),
    path("i/<uuid:invoice_id>", invoice_page, name="invoice-page"),
    path("identity/return", identity_return, name="identity-return"),
    path("pay/", include("apps.methods.urls")),
    path("dashboard/", include("apps.dashboard.urls")),
    path("ops/", include("apps.compliance.urls")),
    path("api/schema", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs", SpectacularSwaggerSplitView.as_view(url_name="schema"), name="docs"),
]
if settings.DJANGO_ADMIN_ENABLED:
    urlpatterns.append(path("admin/", admin.site.urls))
