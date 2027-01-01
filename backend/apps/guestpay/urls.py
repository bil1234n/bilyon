from django.urls import path

from apps.guestpay import views

urlpatterns = [
    path("me/guest-pay", views.GuestPaySettingsView.as_view()),
    path("me/guest-pay/face", views.LinkFaceView.as_view()),
    path("me/guest-pay/<uuid:guest_id>/not-me", views.NotMeView.as_view()),
    path("guest", views.StartView.as_view()),
    path("guest/<uuid:guest_id>", views.GuestView.as_view()),
    path("guest/<uuid:guest_id>/code", views.CodeView.as_view()),
    path("guest/<uuid:guest_id>/face", views.FaceView.as_view()),
    path("guest/<uuid:guest_id>/confirm", views.ConfirmView.as_view()),
    path("identity/simulated/<uuid:check_id>", views.SimulatedCheckView.as_view()),
]
