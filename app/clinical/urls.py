from django.urls import path

from .list_views import clinical_list
from .problem_views import problem_list

urlpatterns = [
    path("chart/<slug:handle>/problems/", problem_list, name="problems"),
    path("chart/<slug:handle>/medications/", clinical_list, {"section": "medications"}, name="medications"),
    path("chart/<slug:handle>/allergies/", clinical_list, {"section": "allergies"}, name="allergies"),
]
