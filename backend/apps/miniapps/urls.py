from django.urls import path

from apps.miniapps import views

urlpatterns = [
    path("miniapps", views.MiniAppsView.as_view()),
    path("miniapps/<uuid:app_id>/intents", views.CreateIntentView.as_view()),
    path("miniapps/intents/<uuid:intent_id>", views.IntentDetailView.as_view()),
    path("miniapps/intents/<uuid:intent_id>/approve", views.ApproveIntentView.as_view()),
]
