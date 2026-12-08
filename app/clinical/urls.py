from django.urls import path

from .list_views import clinical_list
from .problem_views import problem_list
from .visit_views import visit_workspace, visits

urlpatterns = [
    path("chart/<slug:handle>/visits/", visits, name="visits"),
    path("chart/<slug:handle>/visits/<slug:visit>/", visit_workspace, name="visit_note"),
    path("chart/<slug:handle>/visits/<slug:visit>/review/", visit_workspace, {"page": "review"}, name="visit_review"),
    path("chart/<slug:handle>/visits/<slug:visit>/correction/", visit_workspace, {"page": "correction"}, name="visit_correction"),
    path("chart/<slug:handle>/visits/<slug:visit>/take-over/", visit_workspace, {"page": "takeover"}, name="visit_takeover"),
    path("chart/<slug:handle>/problems/", problem_list, name="problems"),
    path("chart/<slug:handle>/medications/", clinical_list, {"section": "medications"}, name="medications"),
    path("chart/<slug:handle>/allergies/", clinical_list, {"section": "allergies"}, name="allergies"),
]
