from django.urls import path

from apps.ledger import views

urlpatterns = [
    path("me", views.MeView.as_view()),
    path("wallets", views.WalletsView.as_view()),
    path("sandbox/deposits", views.SandboxDepositView.as_view()),
    path("transfers", views.TransferView.as_view()),
    path("transactions", views.TransactionsView.as_view()),
    path("transactions/<uuid:entry_id>", views.TransactionDetailView.as_view()),
]
