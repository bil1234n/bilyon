from django.urls import path

from apps.links import views

urlpatterns = [
    path("links", views.LinksView.as_view()),
    path("links/<uuid:link_id>", views.LinkDetailView.as_view()),
    path("links/<uuid:link_id>/claim", views.ClaimLinkView.as_view()),
    path("links/<uuid:link_id>/cancel", views.CancelLinkView.as_view()),
    path("public/links/<uuid:link_id>", views.PeekLinkView.as_view()),
]
