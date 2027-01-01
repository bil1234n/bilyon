from django.urls import path

from apps.offline import views

urlpatterns = [
    path("devices", views.DevicesView.as_view()),
    path("devices/<uuid:device_id>", views.DeviceDetailView.as_view()),
    path("offline/server-key", views.ServerKeyView.as_view()),
    path("offline/bootstrap", views.BootstrapView.as_view()),
    path("offline/load", views.LoadView.as_view()),
    path("offline/allowances", views.AllowancesView.as_view()),
    path("offline/allowances/<uuid:allowance_id>/release", views.ReleaseAllowanceView.as_view()),
    path("offline/sync", views.SyncView.as_view()),
    path("offline/audit", views.AuditView.as_view()),
]
