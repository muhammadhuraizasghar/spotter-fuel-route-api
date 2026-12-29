from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("health/", views.health, name="health"),
    path("api/health/", views.health, name="api-health"),
    path("api/route/", views.route_api, name="route-api"),
]
