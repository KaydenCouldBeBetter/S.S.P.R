"""Render patient-scoped lists and handle their form submissions."""

from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from patients.registration_confirmation import claim_confirmation, issue_confirmation
from patients.views import PatientSearchExceptionFilter

from . import chart, chart_actions, clinical_lists
from .chart_views import chart_context
from .list_forms import AllergyForm, MedicationForm, RecordSelection, ReviewForm
from .vitals import VitalsConflict, VitalsInvalid, VitalsNotFound, VitalsUnavailable

_LIST_CONFIG = {
    "medications": (MedicationForm, clinical_lists.MEDICATION_FIELDS, "Medication"),
    "allergies": (AllergyForm, clinical_lists.ALLERGY_FIELDS, "Allergy"),
}


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_variables()
def clinical_list(request, handle, section):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    action = request.POST.get("action") if request.method == "POST" else None
    form_type, fields, object_type = _LIST_CONFIG[section]
    roles = chart.CHART_ROLES if action in (None, "history") else clinical_lists.WRITE_ALIASES
    patient_id, denial = chart_actions.selected(request, handle, roles, object_type)
    if denial is not None:
        return denial
    try:
        return _workspace(request, handle, patient_id, section, action, form_type, fields, object_type)
    except chart_actions.FAILURES as error:
        return chart_actions.failure(error)


@sensitive_variables()
def _workspace(request, handle, patient_id, section, action, form_type, fields, object_type):
    actor = request.user
    target = {"handle": handle, "section": section}
    if action == "review":
        form = ReviewForm(request.POST)
        if not form.is_valid():
            raise VitalsInvalid
        try:
            clinical_lists.mark_reviewed(actor, patient_id, section, form.cleaned_data["encounter_id"])
        except VitalsNotFound:
            return chart_actions.refuse(actor, object_type, status=404, message="The selected review could not be recorded.")
        return redirect("patients:chart_section", **target)

    record_id = None
    if action in ("edit", "history", "confirm") or (action == "save" and request.POST.get("record_id")):
        selection = RecordSelection(request.POST)
        if not selection.is_valid():
            raise VitalsInvalid
        record_id = selection.cleaned_data["record_id"]

    if action not in (None, "new", "edit", "save", "confirm", "history"):
        raise VitalsInvalid

    if action == "history":
        if section != "medications":
            raise VitalsInvalid
        try:
            record, history = clinical_lists.dose_history(actor, patient_id, record_id)
        except VitalsNotFound:
            return chart_actions.refuse(actor, object_type, status=404, message="The selected entry was not found.")
        projection = chart.read_chart(actor, patient_id=patient_id)
        return render(request, "patients/chart/clinical_list.html", {
            **chart_context(request, handle, section, projection),
            "record": record,
            "dose_history": history,
        })

    records, stamp = clinical_lists.read_list(actor, patient_id, section)
    record = next((row for row in records if row["RecordId"] == record_id), None)
    if record_id is not None and record is None:
        return chart_actions.refuse(actor, object_type, status=404, message="The selected entry was not found.")

    context = {}
    status = 200
    if action in ("save", "confirm"):
        form = form_type(request.POST, record=record)
        if form.is_valid():
            receipt = _confirm_error(request, patient_id, section, form, action)
            if receipt is None:
                try:
                    clinical_lists.save_entry(actor, patient_id, section, form)
                except VitalsConflict:
                    # The create procedure's conflict and its active-allergen
                    # unique-index race have the same resolution.
                    if section != "allergies" or record is not None:
                        raise
                    form.add_error("allergen", "That allergy is already on the active list.")
                    status = 409
                else:
                    return redirect("patients:chart_section", **target)
            context["receipt"] = receipt
        else:
            status = 400
        context["entry_form"] = form
    elif action in ("new", "edit"):
        if record and record["Status"] == "EnteredInError":
            return chart_actions.failure(VitalsConflict())
        initial = {name: record[column] for name, column in fields.items()} if record else {}
        context["entry_form"] = form_type(initial=initial, record=record)

    projection = chart.read_chart(actor, patient_id=patient_id)
    shell = chart_context(request, handle, section, projection)
    if section == "allergies":
        # The banner and the page body must show the same allergy state, so both come from the list read:
        # it has this tab's review stamp even when the role's chart read has none (the Medical Assistant's
        # rooming view), and a change between the two reads can't make them disagree.
        shell["review_stamps"] = {**shell["review_stamps"], "Allergy": stamp}
        shell["allergies"] = [row for row in records if row["Status"] == "Active"]
    return render(request, "patients/chart/clinical_list.html", {
        **shell,
        **context,
        "record": record,
        "active": [row for row in records if row["Status"] == "Active"],
        "inactive": [row for row in records if row["Status"] != "Active"],
        "stamp": stamp,
        "can_write": actor.role_code in clinical_lists.WRITE_ALIASES,
        "allergy_form": AllergyForm() if section == "allergies" else None,
    }, status=status)


@sensitive_variables()
def _confirm_error(request, patient_id, section, form, action):
    if form.cleaned_data.get("status") != "EnteredInError":
        if action == "confirm":
            raise VitalsConflict
        return None
    details = {
        **form.cleaned_data,
        "row_version": form.cleaned_data["row_version"].hex(),
        "action": "clinical_list_mark_error",
        "patient": patient_id,
        "section": section,
        "entry": form.record["RecordId"],
    }
    staff_id, session_key = request.user.pk, request.session.session_key
    if action == "confirm":
        if not claim_confirmation(request.POST.get("receipt"), staff_id, session_key, details):
            raise VitalsConflict
        return None
    receipt = issue_confirmation(staff_id, session_key, details)
    if not receipt:
        raise VitalsUnavailable
    return receipt
