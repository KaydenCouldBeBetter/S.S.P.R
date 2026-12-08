from django.urls import path

from .amendment_views import chart_amendments
from .list_views import clinical_list
from .problem_views import problem_list
from .visit_views import visit_workspace, visits
from .worklist_views import today

urlpatterns = [
    path("today/", today, name="today"),
    path("chart/<slug:handle>/amendments/", chart_amendments, name="chart_amendments"),
    path("chart/<slug:handle>/visits/", visits, name="visits"),
    path("chart/<slug:handle>/visits/<slug:visit>/", visit_workspace, name="visit_note"),
    path("chart/<slug:handle>/visits/<slug:visit>/amendment/", visit_workspace, {"page": "amendment"}, name="visit_amendment"),
    path("chart/<slug:handle>/visits/<slug:visit>/review/", visit_workspace, {"page": "review"}, name="visit_review"),
    path("chart/<slug:handle>/visits/<slug:visit>/correction/", visit_workspace, {"page": "correction"}, name="visit_correction"),
    path("chart/<slug:handle>/visits/<slug:visit>/take-over/", visit_workspace, {"page": "takeover"}, name="visit_takeover"),
    path("chart/<slug:handle>/problems/", problem_list, name="problems"),
    path("chart/<slug:handle>/medications/", clinical_list, {"section": "medications"}, name="medications"),
    path("chart/<slug:handle>/allergies/", clinical_list, {"section": "allergies"}, name="allergies"),
]
