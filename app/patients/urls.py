from django.urls import path

from .front_desk_views import front_desk_workspace
from .registration_views import patient_registration
from .views import patient_search

app_name = "patients"

urlpatterns = [
    path("search/", patient_search, name="search"),
    path("register/", patient_registration, name="register"),
    path("<int:patient_id>/front-desk/", front_desk_workspace, name="front_desk"),
]
