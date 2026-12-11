"""Open an audited chart through a session-scoped patient handle."""

from django import forms
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import Role
from patients.views import PatientSearchExceptionFilter

from . import chart, flags, patient_workspace, vitals

_TABS = {
    "summary": "Summary",
    "medications": "Medications",
    "allergies": "Allergies",
    "problems": "Problems",
}
_UNAVAILABLE = "Chart is temporarily unavailable."
_NOT_FOUND = "The selected chart was not found."
_DENIED = "You do not have access to the patient chart."


def _response(message, status):
    return HttpResponse(message, status=status, content_type="text/plain")


def _denial(request):
    actor = request.user
    if not actor.is_authenticated:
        return redirect_to_login(reverse("patients:search"), reverse("account_login"))
    if actor.is_active:
        if actor.role_code in chart.CHART_ROLES:
            return None
        try:
            chart.audit_chart_denial(actor)
        except (vitals.VitalsUnavailable, vitals.VitalsDenied):
            return _response(_UNAVAILABLE, 503)
    return _response(_DENIED, 403)


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_POST
def open_chart(request):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    denial = _denial(request)
    if denial is not None:
        return denial
    try:
        patient_id = forms.IntegerField(min_value=1, max_value=2_147_483_647).clean(request.POST.get("patient_id"))
    except forms.ValidationError:
        return _response("Choose a patient.", 400)
    handle = patient_workspace.select_patient(request.session, patient_id)
    return redirect("patients:chart_summary", handle=handle)


@never_cache
@require_http_methods(["GET", "HEAD"])
def chart_workspace(request, handle, section="summary"):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    denial = _denial(request)
    if denial is not None:
        return denial
    patient_id = patient_workspace.selected_patient(request.session, handle)
    if patient_id is None or section not in _TABS:
        return _response(_NOT_FOUND, 404)
    context = {}
    try:
        sections = chart.read_chart(request.user, patient_id=patient_id)
        if section == "summary":
            context = {
                "open_flags": flags.list_flags(request.user, patient_id=patient_id),
                "can_resolve_flags": request.user.role_code in flags.RESOLVE_ROLES,
            }
    except vitals.VitalsNotFound:
        return _response(_NOT_FOUND, 404)
    except vitals.VitalsDenied:
        return _response(_DENIED, 403)
    except (vitals.VitalsUnavailable, vitals.VitalsInvalid):
        return _response(_UNAVAILABLE, 503)
    return render(request, "patients/chart.html", {**chart_context(request, handle, section, sections), **context})


def chart_context(request, handle, section, sections):
    patient = sections["patient"][0]
    today = timezone.localdate()
    dob = patient["DateOfBirth"]
    age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    return {
        **sections,
        "patient": patient,
        "age": age,
        "is_ma": request.user.role_code == Role.MEDICAL_ASSISTANT,
        "handle": handle,
        "section": section,
        "title": "Visits" if section == "visits" else _TABS[section],
        "tabs": _TABS,
        "review_stamps": {review["ListType"]: review for review in sections.get("reviews", [])},
        # Stored times are UTC, so "today" for "Vitals today" is the UTC date too.
        "today_iso": timezone.now().date().isoformat(),
    }
