"""Rooming entry, single-use confirmation, and audited reading history."""

from django import forms
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db import Error
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST

from accounts.models import Role
from patients.registration_confirmation import claim_confirmation, issue_confirmation
from patients.views import PatientSearchExceptionFilter

from . import chart_actions, flags, intake, patient_workspace, vitals
from .chart_views import _TABS as CHART_TABS
from .rooming_forms import IntakeForm, MarkErrorForm, VitalsEntryForm, reading_warnings

READ_ROLES = (Role.MEDICAL_ASSISTANT, Role.NURSE, Role.PROVIDER)
WRITE_ROLES = (Role.MEDICAL_ASSISTANT, Role.NURSE)
_UNAVAILABLE = "Vitals are temporarily unavailable. Check the history before trying to save again."
_DENIED = "You do not have access to this vitals action."
_MISSING = "The selected patient, encounter or reading is unavailable."
_INTAKE_SELECTION = "rooming_intake_encounter"
# The 06b check table (spec 08 §9.4): row label, the reading columns it shows and their unit.
_CHECK_MEASURES = (
    ("bp", "Blood pressure", ("SystolicMmHg", "DiastolicMmHg"), "mmHg"),
    ("pulse", "Pulse", ("PulseBpm",), "beats/min"),
    ("spo2", "SpO₂", ("SpO2Pct",), "%"),
    ("temp", "Temperature", ("TempF",), "°F"),
    ("weight", "Weight", ("WeightLb",), "lb"),
    ("height", "Height", ("HeightIn",), "in"),
    ("resp", "Respiratory rate", ("RespRatePerMin",), "breaths/min"),
    ("pain", "Pain", ("PainScore",), "of 10"),
)
_FORM_TO_READING = {
    "systolic_mmhg": "SystolicMmHg", "diastolic_mmhg": "DiastolicMmHg", "pulse_bpm": "PulseBpm", "temp_f": "TempF",
    "weight_lb": "WeightLb", "height_in": "HeightIn", "spo2_pct": "SpO2Pct",
    "resp_rate_per_min": "RespRatePerMin", "pain_score": "PainScore",
}
_BADGE_TONES = {"severe": "critical", "warning": "warning", "notice": "info"}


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
    handle = patient_workspace.select_patient(request.session, selected)
    return redirect("patients:rooming", handle=handle)


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def rooming_workspace(request, handle):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    action = request.POST.get("action") if request.method == "POST" else None
    if action in ("select_intake", "save_intake"):
        roles = READ_ROLES if action == "select_intake" else WRITE_ROLES
        patient_id, denial = chart_actions.selected(request, handle, roles, "Encounter")
        if denial is not None:
            return denial
    else:
        denial = _check_role(request, WRITE_ROLES if request.method == "POST" else READ_ROLES)
        if denial is not None:
            return denial
        patient_id = patient_workspace.selected_patient(request.session, handle)
        if patient_id is None:
            return _failure(_MISSING, 404)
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


@sensitive_variables()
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
    form = VitalsEntryForm(request.POST if action in ("save", "edit", "confirm") else None)
    form.fields["encounter_id"] = visit_field
    context = {
        "patient": patient, "age": age, "form": form, "can_write": can_write,
        "open_visits": open_visits, "handle": handle,
        # Chart layout (spec 08 §3.4, §3.5). The rooming read carries no allergies, so the banner says so
        # and links to the Allergies tab instead of showing a state it has not read.
        "tabs": CHART_TABS, "section": "vitals", "title": "Vitals", "allergies_elsewhere": True,
        "is_ma": request.user.role_code == Role.MEDICAL_ASSISTANT,
    }
    status = 200

    intake_form = None
    if action == "select_intake":
        try:
            encounter_id = forms.IntegerField(min_value=1, max_value=2_147_483_647).clean(request.POST.get("encounter_id"))
        except forms.ValidationError:
            return _failure(_MISSING, 400)
        if not any(visit["EncounterId"] == encounter_id for visit in visits):
            return chart_actions.refuse(request.user, "Encounter", status=404, message=_MISSING)
        request.session[_INTAKE_SELECTION] = {"handle": handle, "encounter_id": encounter_id}
        return redirect("patients:rooming", handle=handle)
    elif action == "save_intake":
        intake_form = IntakeForm(request.POST)
        if intake_form.is_valid():
            encounter_id = intake_form.cleaned_data["encounter_id"]
            if not any(visit["EncounterId"] == encounter_id for visit in visits):
                return chart_actions.refuse(request.user, "Encounter", status=404, message=_MISSING)
            request.session[_INTAKE_SELECTION] = {"handle": handle, "encounter_id": encounter_id}
            try:
                intake.save_intake(request.user, **intake_form.cleaned_data)
            except vitals.VitalsConflict:
                status = 409
            else:
                messages.success(request, "Intake saved.")
                return redirect("patients:rooming", handle=handle)
        else:
            status = 400
    elif action in ("save", "edit", "confirm"):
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

    # The check step compares with the last reading, so both steps read the same audited history.
    context["readings"] = vitals.list_vitals(request.user, patient_id=patient_id)
    context.update(_last_readings(context["readings"]))
    # 06a: the last weight and height sit under their inputs, linked by aria-describedby as help text.
    for name, column, unit in (("weight_lb", "WeightLb", "lb"), ("height_in", "HeightIn", "in")):
        last = context["last_values"].get(column)
        if last:
            form.fields[name].help_text = f'Last: {last["value"]} {unit} ({last["taken_at"]:%b} {last["taken_at"].day})'
    if "receipt" in context:
        context["check_rows"] = _check_rows(form.cleaned_data, context["warnings"], context["last_reading"])
    else:
        context["open_flags"] = flags.list_flags(request.user, patient_id=patient_id)
        context["can_resolve_flags"] = request.user.role_code in flags.RESOLVE_ROLES
        context.update(_intake_context(
            request, handle, patient_id, visits, intake_form, conflict=action == "save_intake" and status == 409,
        ))
    return render(request, "patients/rooming.html", context, status=status)


def _active_newest_first(readings):
    active = [row for row in readings if row["Status"] == "Active"]
    return sorted(active, key=lambda row: row["TakenAt"], reverse=True)


def _last_readings(readings):
    """The newest active reading, and the newest active value of each measure for the entry hints."""
    active = _active_newest_first(readings)
    last_values = {}
    for row in active:
        for column in _FORM_TO_READING.values():
            if column not in last_values and row[column] is not None:
                last_values[column] = {"value": row[column], "taken_at": row["TakenAt"]}
    return {"last_reading": active[0] if active else None, "last_values": last_values}


def _measure_text(values, columns, unit):
    if any(values.get(column) is None for column in columns):
        return ""
    return "/".join(f"{values[column]}" for column in columns) + f" {unit}"


def _check_rows(cleaned, warnings, last_reading):
    """Rows for the 06b table: today's value with its warning words, and the last saved value."""
    today = {column: cleaned[name] for name, column in _FORM_TO_READING.items()}
    rows = []
    for key, label, columns, unit in _CHECK_MEASURES:
        value = _measure_text(today, columns, unit)
        if not value:
            continue
        rows.append({
            "label": label, "today": value,
            "last": _measure_text(last_reading, columns, unit) if last_reading else "",
            "badges": [(_BADGE_TONES.get(warning.severity, "info"), warning.word, warning.label)
                       for warning in warnings if warning.measure == key],
        })
    return rows


@sensitive_variables()
def _intake_context(request, handle, patient_id, visits, submitted, *, conflict):
    """Verify the encounter is in this patient's audited list before reading its intake."""
    if not visits:
        return {}

    selected = next((visit for visit in visits if visit["Status"] in intake.ROOMING_STATUSES), visits[0])
    saved_selection = request.session.get(_INTAKE_SELECTION)
    if saved_selection and saved_selection["handle"] == handle:
        selected = next((visit for visit in visits if visit["EncounterId"] == saved_selection["encounter_id"]), selected)
    if submitted is not None:
        requested = submitted["encounter_id"].value()
        try:
            encounter_id = forms.IntegerField(min_value=1, max_value=2_147_483_647).clean(requested)
        except forms.ValidationError:
            raise vitals.VitalsInvalid from None
        selected = next((visit for visit in visits if visit["EncounterId"] == encounter_id), None)
        if selected is None:
            raise vitals.VitalsNotFound

    record = intake.get_intake(request.user, patient_id=patient_id, encounter_id=selected["EncounterId"])
    can_edit = request.user.role_code in WRITE_ROLES and record["Status"] in intake.ROOMING_STATUSES
    form = submitted
    draft = None
    if conflict:
        draft = {"ChiefComplaint": submitted["chief_complaint"].value(), "IntakeNotes": submitted["intake_notes"].value()}
    if can_edit and (form is None or conflict):
        displayed = draft if conflict else record
        form = IntakeForm(initial={
            "encounter_id": record["EncounterId"], "row_version": record["RowVersion"],
            "chief_complaint": displayed["ChiefComplaint"], "intake_notes": displayed["IntakeNotes"],
        })
    return {
        "intake": record, "intake_form": form, "intake_visits": visits, "intake_visit": selected,
        "can_edit_intake": can_edit, "intake_conflict": conflict, "intake_draft": draft,
    }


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
        )
        return 200

    vitals.save_vitals(request.user, encounter_id=form.cleaned_data["encounter_id"], **form.measurements())
    messages.success(request, "Vitals saved.")
    for warning in warnings:
        if not warning.requires_confirmation:
            messages.info(request, warning.label)
    return None
