from django.urls import path

from apps.merchants import views

urlpatterns = [
    # merchant account (owner app session)
    path("businesses", views.BusinessesView.as_view()),
    path("merchants", views.MerchantsView.as_view()),
    path("merchants/me", views.MyMerchantView.as_view()),
    path("merchants/me/keys", views.KeysView.as_view()),
    path("merchants/me/keys/<uuid:key_id>", views.KeyDetailView.as_view()),
    path("merchants/me/webhooks", views.WebhooksView.as_view()),
    path("merchants/me/webhooks/<uuid:webhook_id>", views.WebhookDetailView.as_view()),
    path("merchants/me/webhooks/<uuid:webhook_id>/test", views.WebhookTestView.as_view()),
    path("merchants/me/deliveries", views.DeliveriesView.as_view()),
    path("merchants/me/deliveries/<int:delivery_id>/retry", views.DeliveryRetryView.as_view()),
    path("merchants/me/payouts", views.PayoutView.as_view()),
    path("merchants/lookup/<str:short_code>", views.LookupMerchantView.as_view()),
    # merchant API (secret key or owner session)
    path("checkout/initialize", views.InitializeView.as_view()),
    path("checkout/verify/<str:tx_ref>", views.VerifyView.as_view()),
    path("checkout/<str:tx_ref>/push", views.PushView.as_view()),
    path("checkout/<str:tx_ref>/cancel", views.CancelView.as_view()),
    path("checkout/<str:tx_ref>/capture", views.CaptureView.as_view()),
    path("partners", views.PartnersView.as_view()),
    path("partners/<uuid:partner_id>", views.PartnerDetailView.as_view()),
    path("refunds", views.RefundsView.as_view()),
    path("payments", views.PaymentsView.as_view()),
    path("customers", views.CustomersView.as_view()),
    path("events", views.EventsView.as_view()),
    path("merchants/me/logs", views.RequestLogsView.as_view()),
    # customers (app session)
    path("pay/prompts", views.PromptsView.as_view()),
    path("pay/merchant", views.BuyGoodsView.as_view()),
    path("pay/checkout/<uuid:payment_id>", views.CustomerPaymentView.as_view()),
    path("pay/checkout/<uuid:payment_id>/confirm", views.ConfirmView.as_view()),
    path("pay/checkout/<uuid:payment_id>/decline", views.DeclineView.as_view()),
    # public (hosted checkout page)
    path("public/checkout/<uuid:payment_id>", views.PublicPaymentView.as_view()),
    path("public/checkout/<uuid:payment_id>/push", views.PublicPushView.as_view()),
    path("public/checkout/<uuid:payment_id>/simulate", views.PublicSimulateView.as_view()),
]
