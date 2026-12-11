"""Render today's audited queue and post chart opens through the shared selection.

Enke might ask why a patient name is a button. The form carries the internal ID
in the POST body and the chart URL receives only the opaque session handle.
"""

from django.contrib.auth.views import redirect_to_login
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_http_methods

from accounts.models import Role
from patients.views import PatientSearchExceptionFilter

from . import chart_actions, worklist
from .vitals import VitalsDenied, VitalsInvalid

_STATUS = {"CheckedIn": "Checked in", "Roomed": "Roomed", "InProgress": "With provider", "Signed": "Signed"}


@never_cache
@require_http_methods(["GET", "HEAD"])
@sensitive_variables()
def today(request):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    actor = request.user
    if not actor.is_authenticated:
        return redirect_to_login(reverse("patients:today"), reverse("account_login"))
    if not actor.is_active:
        return chart_actions.failure(VitalsDenied())
    if actor.role_code not in worklist.ALIASES:
        return chart_actions.refuse(actor, "Worklist_List")

    scope = request.GET.get("scope", "all")
    if scope not in ("all", "mine"):
        return chart_actions.failure(VitalsInvalid())
    mine_only = scope == "mine"
    provider = actor.role_code == Role.PROVIDER
    if mine_only and not provider:
        return chart_actions.refuse(actor, "Worklist_List")

    try:
        practice_date, rows = worklist.list_today(actor, mine_only=mine_only)
    except chart_actions.FAILURES as error:
        return chart_actions.failure(error)
    for row in rows:
        row["StatusLabel"] = _STATUS.get(row["Status"], row["Status"])
    # Same rows, split for display: the queue first, then visits already signed today.
    waiting = [row for row in rows if row["Status"] != "Signed"]
    done = [row for row in rows if row["Status"] == "Signed"]
    return render(request, "patients/worklist.html", {
        "practice_date": practice_date, "rows": rows, "waiting": waiting, "done": done,
        "provider": provider, "mine_only": mine_only, "loaded_at": timezone.now(),
    })
