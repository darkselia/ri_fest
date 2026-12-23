from django.urls import path

from .views import preferences

app_name = "notifications"
urlpatterns = [
    path("", preferences, name="preferences"),
]
