from django.urls import path

from apps.social import views

urlpatterns = [
    path("directory/phone", views.PhoneLookupView.as_view()),
    path("directory/<str:handle>", views.DirectoryView.as_view()),
    path("social/links", views.SocialLinksView.as_view()),
    path("social/links/verify", views.SocialLinkVerifyView.as_view()),
]
