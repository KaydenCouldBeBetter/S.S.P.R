from django.urls import path

from .views import patient_search

app_name = "patients"

urlpatterns = [
    path("search/", patient_search, name="search"),
]
