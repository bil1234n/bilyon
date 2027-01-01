from django.urls import path

from apps.notifications import views

urlpatterns = [
    path("notifications", views.NotificationsView.as_view()),
    path("notifications/read", views.NotificationsReadView.as_view()),
    path("statements", views.StatementsView.as_view()),
    path("statements/download", views.statement_download),
]
