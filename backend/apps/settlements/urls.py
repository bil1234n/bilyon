from django.urls import path

from apps.settlements import views

urlpatterns = [
    path("banks", views.BanksView.as_view()),
    path("bank_accounts", views.BankAccountsView.as_view()),
    path("bank_accounts/resolve", views.ResolveView.as_view()),
    path("bank_accounts/<uuid:account_id>", views.BankAccountDetailView.as_view()),
    path("bank-transfers", views.TransfersView.as_view()),
    path("bank-transfers/lookup", views.TransferLookupView.as_view()),
    path("bank-transfers/<uuid:transfer_id>", views.TransferView.as_view()),
    path("payouts", views.PayoutsView.as_view()),
    path("payouts/<uuid:payout_id>", views.PayoutDetailView.as_view()),
    path("bulk-payouts", views.BulkPayoutsView.as_view()),
    path("bulk-payouts/<uuid:batch_id>", views.BulkPayoutView.as_view()),
    path("bulk-payouts/<uuid:batch_id>/approve", views.BulkApproveView.as_view()),
    path("bulk-payouts/<uuid:batch_id>/cancel", views.BulkCancelView.as_view()),
]
