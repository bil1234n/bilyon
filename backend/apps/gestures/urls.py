from django.urls import path

from apps.gestures import views

urlpatterns = [
    path("gestures", views.GesturesView.as_view()),
    path("gestures/incoming", views.IncomingView.as_view()),
    path("gestures/<uuid:session_id>/decline", views.DeclineView.as_view()),
]
