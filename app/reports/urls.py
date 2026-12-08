from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("", views.report_index, name="index"),
    path("billing-encounters/", views.billing_encounters, name="billing_encounters"),
    path("security-events/", views.security_events, name="security_events"),
]
