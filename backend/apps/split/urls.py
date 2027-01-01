from django.urls import path

from apps.split import views

urlpatterns = [
    path("split/bills", views.BillsView.as_view()),
    path("split/bills/<uuid:bill_id>", views.BillView.as_view()),
    path("split/bills/<uuid:bill_id>/remind", views.RemindView.as_view()),
    path("split/shakes", views.ShakeView.as_view()),
    path("split/groups/<uuid:group_id>", views.GroupView.as_view()),
    path("split/groups/<uuid:group_id>/pay", views.PayShareView.as_view()),
]
