from django.urls import path

from apps.dashboard import views

app_name = "dash"
urlpatterns = [
    path("", views.overview, name="overview"),
    path("login", views.login_view, name="login"),
    path("login/poll", views.login_poll, name="login_poll"),
    path("logout", views.logout_view, name="logout"),
    path("security", views.security_view, name="security"),
    path("welcome", views.onboarding, name="onboarding"),
    path("mode/<str:mode>", views.set_mode, name="mode"),
    path("payments", views.payments, name="payments"),
    path("payments.csv", views.payments_csv, name="payments_csv"),
    path("payments/new", views.new_payment, name="new_payment"),
    path("payments/<uuid:payment_id>", views.payment_detail, name="payment"),
    path("customers", views.customers, name="customers"),
    path("links", views.links, name="links"),
    path("invoices", views.invoices, name="invoices"),
    path("subscriptions", views.subscriptions, name="subscriptions"),
    path("payouts", views.payouts, name="payouts"),
    path("pay-people", views.bulk_view, name="bulk"),
    path("pay-people/example.csv", views.bulk_example, name="bulk_example"),
    path("pay-people/<uuid:batch_id>", views.bulk_detail, name="bulk_detail"),
    path("partners", views.partners_view, name="partners"),
    path("counter-card", views.counter_card, name="counter_card"),
    path("developers", views.developers, name="developers"),
    path("disputes", views.disputes, name="disputes"),
    path("disputes/<uuid:dispute_id>", views.dispute_detail, name="dispute"),
    path("team", views.team_view, name="team"),
    path("switch/<uuid:merchant_id>", views.switch_business, name="switch"),
    path("settings", views.settings_view, name="settings"),
]
