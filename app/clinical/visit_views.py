"""Open a scoped encounter and render or submit the visit-note workflow."""

from datetime import timedelta
from secrets import token_urlsafe

from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from patients.registration_confirmation import claim_confirmation, issue_confirmation
from patients.views import PatientSearchExceptionFilter

from . import amendments, chart, chart_actions, intake, problems, visit_notes
from .amendment_views import render_amendments
from .chart_views import _response, chart_context
from .problem_forms import DiagnosisSearchForm
from .visit_forms import (
    AddendumForm, DiagnosisForm, EncounterSelection, MarkDiagnosisForm, NoteForm,
    SignForm, TakeoverForm,
)
from .vitals import VitalsConflict, VitalsInvalid, VitalsUnavailable

_SESSION_VISIT = "visit_note_encounters"
_MAX_VISITS = 5
_ADDENDUM_RECEIPT_TTL = timedelta(minutes=30)
_OBJECT = "VisitNote"
_LOCKED = {"Signed", "Cancelled"}
_DETAIL_WRITES = {
    "save_draft": (NoteForm, visit_notes.save_note),
    "save_review": (NoteForm, visit_notes.save_note),
    "save_diagnosis": (DiagnosisForm, visit_notes.save_diagnosis),
    "add_addendum": (AddendumForm, visit_notes.add_addendum),
}


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_variables()
def visits(request, handle):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    patient_id, denial = chart_actions.selected(request, handle, visit_notes.READ_ALIASES, _OBJECT)
    if denial is not None:
        return denial
    try:
        return _visit_list(request, handle, patient_id)
    except chart_actions.FAILURES as error:
        return chart_actions.failure(error)


@sensitive_variables()
def _visit_list(request, handle, patient_id):
    actor = request.user
    if request.method == "POST":
        form = EncounterSelection(request.POST)
        if not form.is_valid():
            raise VitalsInvalid
        encounter_id = form.cleaned_data["encounter_id"]
        rows = visit_notes.list_visits(actor, patient_id)
        if not any(row["EncounterId"] == encounter_id for row in rows):
            return chart_actions.refuse(actor, _OBJECT, status=404, message="The selected visit was not found.")
        encounters = _selected_visits(request, handle)
        # Reopening a visit reuses its token, so opening the signed note in a new tab again and again
        # can't push out the token of the visit being written in the first tab.
        visit = next((token for token, chosen in encounters.items() if chosen == encounter_id), None)
        if visit is None:
            visit = token_urlsafe(18)
        else:
            del encounters[visit]   # re-added last, as the most recent
        encounters[visit] = encounter_id
        request.session[_SESSION_VISIT] = {
            "patient": handle, "encounters": dict(list(encounters.items())[-_MAX_VISITS:]),
        }
        return redirect("patients:visit_note", handle=handle, visit=visit)

    rows = visit_notes.list_visits(actor, patient_id)
    context = _chart_context(request, handle, patient_id)
    return render(request, "patients/chart/visit_list.html", {**context, "visits": rows})


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_variables()
def visit_workspace(request, handle, visit, page="detail"):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    roles = visit_notes.READ_ALIASES if page == "detail" and request.method != "POST" else problems.PROVIDER_ALIAS
    object_type = "Amendment" if page == "amendment" else _OBJECT
    patient_id, denial = chart_actions.selected(request, handle, roles, object_type)
    if denial is not None:
        return denial

    encounter_id = _selected_visits(request, handle).get(visit)
    if encounter_id is None:
        return _response("Reload this visit from the Visits list.", 404)

    target = {"handle": handle, "visit": visit}
    try:
        if page == "detail":
            return _detail(request, target, patient_id, encounter_id)
        if page == "amendment":
            return render_amendments(request, handle, patient_id, visit=visit, encounter_id=encounter_id)
        if page == "review":
            return _review(request, target, patient_id, encounter_id)
        if page == "correction":
            return _correction(request, target, patient_id, encounter_id)
        return _takeover(request, target, patient_id, encounter_id)
    except chart_actions.FAILURES as error:
        return chart_actions.failure(error)


def _selected_visits(request, handle):
    selected = request.session.get(_SESSION_VISIT)
    if selected and constant_time_compare(handle, selected["patient"]):
        return selected["encounters"].copy()
    return {}


@sensitive_variables()
def _chart_context(request, handle, patient_id):
    projection = chart.read_chart(request.user, patient_id=patient_id)
    return chart_context(request, handle, "visits", projection)


@sensitive_variables()
def _visit_context(request, target, patient_id, encounter_id):
    actor = request.user
    encounter, note, addenda, diagnoses = visit_notes.read_visit(actor, patient_id, encounter_id)
    provider = actor.role_code in problems.PROVIDER_ALIAS
    assigned = note["ProviderStaffUserId"] == actor.pk
    signed = note["Status"] == "Signed"
    open_visit = note["Status"] not in _LOCKED
    return {
        **_chart_context(request, target["handle"], patient_id),
        "visit": target["visit"],
        "encounter": encounter,
        "visit_note": note,
        "addenda": addenda,
        "diagnoses": [row for row in diagnoses if row["Status"] == "Active"],
        "corrections": [row for row in diagnoses if row["Status"] == "EnteredInError"],
        "can_edit_note": provider and assigned and open_visit,
        "can_edit_codes": provider and (signed or (assigned and open_visit)),
        "can_append": provider and signed,
        "can_take_over": provider and open_visit and not assigned,
    }


@sensitive_variables()
def _detail(request, target, patient_id, encounter_id):
    action = request.POST.get("action")
    search = DiagnosisSearchForm()
    results = submitted = None
    receipt_claimed = False
    status = 200
    if request.method == "POST":
        if action == "lookup":
            search = DiagnosisSearchForm(request.POST)
            if search.is_valid():
                results = problems.search_diagnoses(request.user, search.cleaned_data["term"])
            else:
                status = 400
        elif action in _DETAIL_WRITES:
            submitted, status, receipt_claimed = _submit_detail(request, patient_id, encounter_id, action)
            if status == 200:
                return redirect("patients:visit_review" if action == "save_review" else "patients:visit_note", **target)
        else:
            raise VitalsInvalid

    context = _visit_context(request, target, patient_id, encounter_id)
    note = context["visit_note"]
    if action in ("save_draft", "save_review") and submitted is not None:
        context["note_form"] = submitted
    elif context["can_edit_note"]:
        context["note_form"] = NoteForm(initial={
            "note": note["NoteText"], "assessment": note["Assessment"], "plan": note["PlanText"],
            "row_version": note["RowVer"].hex() if note["RowVer"] else "",
        })

    if action == "add_addendum" and submitted is not None:
        context["addendum_form"] = submitted
    elif context["can_append"]:
        context["addendum_form"] = AddendumForm()

    if context["can_append"] and request.method != "HEAD" and (action != "add_addendum" or status == 400):
        if action == "add_addendum" and not receipt_claimed:
            context["addendum_receipt"] = request.POST.get("receipt")
        else:
            details = _receipt_details("visit_addendum", patient_id, encounter_id)
            context["addendum_receipt"] = _issue(request, details, ttl=_ADDENDUM_RECEIPT_TTL)

    context["amendments"] = [row for row in amendments.list_amendments(request.user, patient_id)
                             if row["EncounterId"] == encounter_id]
    context["can_record_amendment"] = request.user.role_code in amendments.RECORD_ALIASES
    taken_positions = {row["Sequence"] for row in context["diagnoses"]}
    return render(request, "patients/chart/visit_note.html", {
        **context,
        "intake": intake.get_intake(request.user, patient_id=patient_id, encounter_id=encounter_id),
        "search_form": search,
        "results": results,
        "diagnosis_form": submitted if action == "save_diagnosis" else None,
        "next_position": next((position for position in range(1, 13) if position not in taken_positions), 1),
    }, status=status)


@sensitive_variables()
def _submit_detail(request, patient_id, encounter_id, action):
    form_type, write = _DETAIL_WRITES[action]
    form = form_type(request.POST)
    claimed = False
    if not form.is_valid():
        return form, 400, claimed
    if action == "save_diagnosis" and not form.cleaned_data["reason"]:
        encounter = visit_notes.read_encounter(request.user, patient_id, encounter_id)
        if encounter["Status"] == "Signed":
            form.add_error("reason", "Enter a reason for changing a signed visit diagnosis.")
            return form, 400, claimed
    if action == "add_addendum":
        details = _receipt_details("visit_addendum", patient_id, encounter_id)
        claimed = _has_claim(request, details)
        if not claimed:
            form.add_error(None, "This addendum may already have been added. Check the Addenda list before entering it again.")
            return form, 409, claimed
    try:
        write(request.user, encounter_id, form)
    except VitalsInvalid:
        form.add_error(None, "Check the submitted fields and try again.")
        return form, 400, claimed
    except VitalsConflict:
        form.add_error(None, "The visit changed or this action is no longer available. Reload and try again.")
        return form, 409, claimed
    return form, 200, claimed


@sensitive_variables()
def _review(request, target, patient_id, encounter_id):
    if request.method == "POST":
        form = SignForm(request.POST)
        if not form.is_valid():
            raise VitalsInvalid
        details = _receipt_details("visit_sign", patient_id, encounter_id, row_version=form.cleaned_data["row_version"].hex())
        if not _has_claim(request, details):
            return _response("This review expired; reload to review again.", 409)
        visit_notes.sign(request.user, encounter_id, form)
        return redirect("patients:visit_note", **target)

    context = _visit_context(request, target, patient_id, encounter_id)
    note = context["visit_note"]
    if context["can_edit_note"] and note["RowVer"] and (note["NoteText"] or "").strip() and request.method == "GET":
        version = note["RowVer"].hex()
        context["sign_form"] = SignForm(initial={"row_version": version})
        context["receipt"] = _issue(request, _receipt_details("visit_sign", patient_id, encounter_id, row_version=version))
    return render(request, "patients/chart/visit_review.html", context)


@sensitive_variables()
def _correction(request, target, patient_id, encounter_id):
    if request.method != "POST":
        return redirect("patients:visit_note", **target)
    form = MarkDiagnosisForm(request.POST)
    if not form.is_valid():
        raise VitalsInvalid
    details = _receipt_details("visit_mark_diagnosis", patient_id, encounter_id, **form.cleaned_data)
    action = request.POST.get("action")
    if action == "confirm":
        if not _has_claim(request, details):
            raise VitalsConflict
        visit_notes.mark_diagnosis(request.user, encounter_id, form)
        return redirect("patients:visit_note", **target)
    if action != "review":
        raise VitalsInvalid

    context = _visit_context(request, target, patient_id, encounter_id)
    # Presentation only. The final POST always delegates authority to SQL.
    if context["can_edit_codes"]:
        context["receipt"] = _issue(request, details)
    return render(request, "patients/chart/visit_correction.html", {**context, "form": form})


@sensitive_variables()
def _takeover(request, target, patient_id, encounter_id):
    form = TakeoverForm(request.POST if request.method == "POST" else None)
    if form.is_bound and form.is_valid():
        visit_notes.take_over(request.user, encounter_id, form)
        return redirect("patients:visit_note", **target)
    context = _visit_context(request, target, patient_id, encounter_id)
    if not form.is_bound:
        form.initial["expected_provider"] = context["encounter"]["ProviderStaffUserId"]
    return render(request, "patients/chart/visit_takeover.html", {
        **context, "form": form,
    }, status=400 if form.is_bound else 200)


@sensitive_variables()
def _receipt_details(action, patient_id, encounter_id, **fields):
    return {"action": action, "patient_id": patient_id, "encounter_id": encounter_id, **fields}


@sensitive_variables()
def _issue(request, details, **options):
    receipt = issue_confirmation(request.user.pk, request.session.session_key, details, **options)
    if receipt is None:
        raise VitalsUnavailable
    return receipt


@sensitive_variables()
def _has_claim(request, details):
    return claim_confirmation(request.POST.get("receipt"), request.user.pk, request.session.session_key, details)
