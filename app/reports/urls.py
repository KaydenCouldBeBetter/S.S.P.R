from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("", views.report_index, name="index"),
    path("follow-up-due/", views.follow_up_due, name="follow_up_due"),
    path("blood-pressure/", views.blood_pressure, name="blood_pressure"),
    path("billing-encounters/", views.billing_encounters, name="billing_encounters"),
    path("missing-codes/", views.missing_codes, name="missing_codes"),
    path("visit-volume/", views.visit_volume, name="visit_volume"),
    path("access-by-patient/", views.access_by_patient, name="access_by_patient"),
    path("access-by-patient/<slug:handle>/", views.access_by_patient_selected, name="access_by_patient_selected"),
    path("access-by-user/", views.access_by_user, name="access_by_user"),
    path("security-events/", views.security_events, name="security_events"),
    path("patient-export/", views.patient_export, name="patient_export"),
    path("patient-export/<slug:handle>/", views.patient_export_selected, name="patient_export_selected"),
]
