from django.urls import include, path

from clinical import chart_views, rooming_views

from .front_desk import FrontDeskOperation
from .front_desk_views import front_desk_correction, front_desk_workspace, open_front_desk
from .registration_views import patient_registration
from .views import patient_search

app_name = "patients"

urlpatterns = [
    path("", include("clinical.urls")),
    path("search/", patient_search, name="search"),
    path("chart/open/", chart_views.open_chart, name="open_chart"),
    path("chart/<slug:handle>/", chart_views.chart_workspace, name="chart_summary"),
    path("chart/<slug:handle>/<slug:section>/", chart_views.chart_workspace, name="chart_section"),
    path("vitals/open/", rooming_views.open_rooming, name="open_rooming"),
    path("vitals/<slug:handle>/", rooming_views.rooming_workspace, name="rooming"),
    path("register/", patient_registration, name="register"),
    path("front-desk/open/", open_front_desk, name="open_front_desk"),
    path("front-desk/<slug:handle>/", front_desk_workspace, name="front_desk"),
    path("front-desk/<slug:handle>/correct-identity/", front_desk_correction,
         {"operation": FrontDeskOperation.CORRECT_IDENTITY}, name="correct_identity"),
    path("front-desk/<slug:handle>/cancel-check-in/", front_desk_correction,
         {"operation": FrontDeskOperation.CANCEL_CHECK_IN}, name="cancel_check_in"),
]
