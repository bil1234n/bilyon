from django.urls import path

from apps.compliance import views

urlpatterns = [
    path("me/kyc", views.KycView.as_view()),
    path("businesses/<uuid:business_id>/check", views.BusinessCheckView.as_view()),
]
