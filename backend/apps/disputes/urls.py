from django.urls import path

from apps.disputes import views

urlpatterns = [
    path("me/payments", views.MyPaymentsView.as_view()),
    path("me/disputes", views.MyDisputesView.as_view()),
    path("me/disputes/<uuid:dispute_id>", views.MyDisputeDetailView.as_view()),
    path("me/disputes/<uuid:dispute_id>/withdraw", views.MyDisputeWithdrawView.as_view()),
    path("disputes", views.DisputesView.as_view()),
    path("disputes/<uuid:dispute_id>", views.DisputeDetailView.as_view()),
    path("disputes/<uuid:dispute_id>/respond", views.DisputeRespondView.as_view()),
    path("disputes/<uuid:dispute_id>/accept", views.DisputeAcceptView.as_view()),
]
