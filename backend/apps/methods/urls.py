from django.urls import path

from apps.methods import views

urlpatterns = [
    path("return/<uuid:attempt_id>", views.come_back, name="pay-return"),
    path("done/<uuid:attempt_id>", views.done_page, name="pay-done"),
    path("callback/<uuid:attempt_id>/<str:token>", views.callback, name="pay-callback"),
    path("card/<uuid:attempt_id>", views.card_page, name="pay-card"),
    path("sandbox/<uuid:attempt_id>", views.sandbox_page, name="pay-sandbox"),
]
