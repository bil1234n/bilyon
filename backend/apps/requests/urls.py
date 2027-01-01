from django.urls import path

from apps.requests import views

urlpatterns = [
    path("requests", views.RequestsView.as_view()),
    path("requests/<uuid:request_id>/pay", views.PayRequestView.as_view()),
    path("requests/<uuid:request_id>/decline", views.DeclineRequestView.as_view()),
    path("requests/<uuid:request_id>/cancel", views.CancelRequestView.as_view()),
]
