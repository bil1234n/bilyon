from django.urls import path

from apps.fx import views

urlpatterns = [
    path("fx/rates", views.RatesView.as_view()),
    path("fx/quotes", views.QuoteView.as_view()),
    path("fx/quotes/<uuid:quote_id>/execute", views.ExecuteQuoteView.as_view()),
]
