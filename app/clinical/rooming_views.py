"""Rooming entry, single-use confirmation, and audited reading history."""

from secrets import token_urlsafe

from django import forms
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db import Error
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import Role
from patients.registration_confirmation import claim_confirmation, issue_confirmation
from patients.views import PatientSearchExceptionFilter

from . import vitals
from .rooming_forms import MarkErrorForm, VitalsEntryForm, reading_warnings

READ_ROLES = (Role.MEDICAL_ASSISTANT, Role.NURSE, Role.PROVIDER)
WRITE_ROLES = (Role.MEDICAL_ASSISTANT, Role.NURSE)
_SESSION_PATIENT = "rooming_patient"
_UNAVAILABLE = "Vitals are temporarily unavailable. Check the history before trying to save again."
_DENIED = "You do not have access to this vitals action."
_MISSING = "The selected patient, encounter or reading is unavailable."


def _failure(message, status):
    return HttpResponse(message, status=status, content_type="text/plain")


def _check_role(request, roles):
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("patients:search"), reverse("account_login"))
    if request.user.is_active and request.user.role_code in roles:
        return None
    try:
        if request.user.is_active:
            vitals.audit_rooming_denial(request.user)
    except vitals.VitalsUnavailable:
        return _failure(_UNAVAILABLE, 503)
    return _failure(_DENIED, 403)


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_POST
def open_rooming(request):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    denial = _check_role(request, READ_ROLES)
    if denial is not None:
        return denial
    patient_id = forms.IntegerField(min_value=1, max_value=2_147_483_647)
    try:
        selected = patient_id.clean(request.POST.get("patient_id"))
    except forms.ValidationError:
        return _failure(_MISSING, 400)
    handle = token_urlsafe(18)
    request.session[_SESSION_PATIENT] = {"handle": handle, "patient_id": selected}
    return redirect("patients:rooming", handle=handle)


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def rooming_workspace(request, handle):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    action = request.POST.get("action") if request.method == "POST" else None
    denial = _check_role(request, WRITE_ROLES if request.method == "POST" else READ_ROLES)
    if denial is not None:
        return denial
    selected = request.session.get(_SESSION_PATIENT)
    if selected is None or not constant_time_compare(handle, selected["handle"]):
        return _failure(_MISSING, 404)
    patient_id = selected["patient_id"]
    try:
        return _workspace(request, handle, patient_id, action)
    except vitals.VitalsDenied:
        return _failure(_DENIED, 403)
    except vitals.VitalsNotFound:
        return _failure(_MISSING, 404)
    except vitals.VitalsInvalid:
        return _failure("Check the entered details.", 400)
    except vitals.VitalsConflict:
        return _failure("This action is unavailable in the encounter's current state.", 409)
    except (Error, vitals.VitalsUnavailable):
        return _failure(_UNAVAILABLE, 503)


def _workspace(request, handle, patient_id, action):
    patient, visits = vitals.rooming_patient(request.user, patient_id=patient_id)
    today = timezone.localdate()
    dob = patient["DateOfBirth"]
    age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    can_write = request.user.role_code in WRITE_ROLES
    open_visits = [visit for visit in visits if visit["Status"] in ("CheckedIn", "Roomed", "InProgress")]
    visit_field = forms.TypedChoiceField(
        label="Encounter", coerce=int,
        choices=[(visit["EncounterId"], f'{visit["CheckInAt"]:%b %d, %Y %H:%M} · {visit["ProviderName"]} · {visit["Status"]}') for visit in open_visits],
    )
    form = VitalsEntryForm(request.POST if request.method == "POST" else None)
    form.fields["encounter_id"] = visit_field
    context = {"patient": patient, "age": age, "form": form, "can_write": can_write, "open_visits": open_visits}
    status = 200

    if action in ("save", "edit", "confirm"):
        status = _process_entry(request, patient_id, form, context, action)
        if status is None:
            return redirect("patients:rooming", handle=handle)
    elif action == "mark_error":
        mark_form = MarkErrorForm(request.POST)
        if not mark_form.is_valid():
            return _failure("Enter a reason to mark the reading in error.", 400)
        reading = next(
            (row for row in vitals.list_vitals(request.user, patient_id=patient_id)
             if row["VitalsId"] == mark_form.cleaned_data["vitals_id"]),
            None,
        )
        if reading is None:
            return _failure(_MISSING, 404)
        vitals.mark_vitals_error(request.user, encounter_id=reading["EncounterId"], **mark_form.cleaned_data)
        messages.success(request, "Reading marked in error.")
        return redirect("patients:rooming", handle=handle)
    elif request.method == "POST":
        return _failure("Choose a vitals action.", 400)

    if "receipt" not in context:
        context["readings"] = vitals.list_vitals(request.user, patient_id=patient_id)
    return render(request, "patients/rooming.html", context, status=status)


def _process_entry(request, patient_id, form, context, action):
    if action == "edit":
        return 200
    if not form.is_valid():
        return 400
    warnings = reading_warnings(form.cleaned_data, adult=context["age"] >= 18)
    # Namespace the receipt and bind the selected encounter, readings and context.
    details = {"action": "save_vitals", "patient_id": patient_id, **form.cleaned_data}
    requires_confirmation = any(warning.requires_confirmation for warning in warnings)
    staff_id = request.user.pk
    session_key = request.session.session_key

    if action == "confirm":
        if not requires_confirmation or not claim_confirmation(request.POST.get("receipt"), staff_id, session_key, details):
            context["error"] = "The confirmation was used, expired or changed. Review the readings again."
            return 409
    elif requires_confirmation:
        receipt = issue_confirmation(staff_id, session_key, details)
        if receipt is None:
            raise vitals.VitalsUnavailable
        context.update(
            receipt=receipt, warnings=warnings,
            context_label=dict(form.fields["pregnancy_context"].choices)[form.cleaned_data["pregnancy_context"]],
            reviewed_readings=[
                (form.fields[name].label, value) for name, value in form.measurements().items() if value is not None
            ],
        )
        return 200

    vitals.save_vitals(request.user, encounter_id=form.cleaned_data["encounter_id"], **form.measurements())
    messages.success(request, "Vitals saved.")
    for warning in warnings:
        if not warning.requires_confirmation:
            messages.info(request, warning.label)
    return None
