from django.urls import path

from apps.agents import views

urlpatterns = [
    path("cashout", views.WithdrawalsView.as_view()),
    path("cashout/<uuid:withdrawal_id>/cancel", views.WithdrawalCancelView.as_view()),
    path("agent/me", views.AgentMeView.as_view()),
    path("agent/float", views.AgentFloatView.as_view()),
    path("agent/cashin", views.AgentCashInView.as_view()),
    path("agent/cashout", views.AgentCashOutView.as_view()),
]
