from django.urls import path

from .amendment_views import chart_amendments
from . import break_glass_views
from . import flag_views
from .list_views import clinical_list
from .problem_views import problem_list
from .visit_views import visit_workspace, visits
from .worklist_views import today

urlpatterns = [
    path("today/", today, name="today"),
    path("break-glass/", break_glass_views.break_glass_search, name="break_glass"),
    path("break-glass/select/", break_glass_views.break_glass_select, name="break_glass_select"),
    path("break-glass/ended/", break_glass_views.break_glass_ended, name="break_glass_ended"),
    path("break-glass/<slug:handle>/", break_glass_views.break_glass_reason, name="break_glass_reason"),
    path("break-glass/<slug:handle>/chart/", break_glass_views.break_glass_chart, name="break_glass_chart"),
    path("break-glass/<slug:handle>/end/", break_glass_views.break_glass_end, name="break_glass_end"),
    path("chart/<slug:handle>/amendments/", chart_amendments, name="chart_amendments"),
    path("chart/<slug:handle>/flag/", flag_views.raise_flag,
         {"source": "patients:chart_summary"}, name="raise_flag"),
    path("chart/<slug:handle>/medications/flag/", flag_views.raise_flag,
         {"source": "patients:medications"}, name="flag_medication"),
    path("chart/<slug:handle>/allergies/flag/", flag_views.raise_flag,
         {"source": "patients:allergies"}, name="flag_allergy"),
    path("chart/<slug:handle>/resolve-flag/", flag_views.resolve_flag,
         {"source": "patients:chart_summary"}, name="resolve_flag"),
    path("vitals/<slug:handle>/flag/", flag_views.raise_flag,
         {"source": "patients:rooming"}, name="rooming_raise_flag"),
    path("vitals/<slug:handle>/resolve-flag/", flag_views.resolve_flag,
         {"source": "patients:rooming"}, name="rooming_resolve_flag"),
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
