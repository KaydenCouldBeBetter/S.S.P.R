from django.urls import include, path

urlpatterns = [
    path("accounts/", include("allauth.urls")),
    path("patients/", include("patients.urls")),
]
