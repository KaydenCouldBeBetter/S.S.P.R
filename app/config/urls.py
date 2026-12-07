from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="patients:search"), name="staff_home"),
    path("accounts/", include("accounts.urls")),
    path("patients/", include("patients.urls")),
]
