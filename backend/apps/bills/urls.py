from django.urls import path

from apps.bills import views

urlpatterns = [
    path("billers", views.BillersView.as_view()),
    path("bills/lookup", views.BillLookupView.as_view()),
    path("bills", views.BillsView.as_view()),
    path("bills/saved", views.SavedBillersView.as_view()),
    path("bills/saved/<uuid:saved_id>", views.SavedBillerDetailView.as_view()),
]
