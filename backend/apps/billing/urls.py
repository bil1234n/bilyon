from django.urls import path

from apps.billing import views

urlpatterns = [
    path("payment_links", views.LinksView.as_view()),
    path("payment_links/<uuid:link_id>", views.LinkDetailView.as_view()),
    path("invoices", views.InvoicesView.as_view()),
    path("invoices/<uuid:invoice_id>/<str:action>", views.InvoiceActionView.as_view()),
    path("plans", views.PlansView.as_view()),
    path("subscriptions", views.MerchantSubscriptionsView.as_view()),
    path("subscriptions/<uuid:sub_id>/cancel", views.MerchantSubscriptionCancelView.as_view()),
    path("pay/links/<str:slug>", views.PayLinkView.as_view()),
    path("pay/invoices/<uuid:invoice_id>", views.PayInvoiceView.as_view()),
    path("pay/plans/<uuid:plan_id>", views.PlanPublicView.as_view()),
    path("me/invoices", views.MyInvoicesView.as_view()),
    path("me/subscriptions", views.MySubscriptionsView.as_view()),
    path("me/subscriptions/<uuid:sub_id>/cancel", views.MySubscriptionCancelView.as_view()),
]
