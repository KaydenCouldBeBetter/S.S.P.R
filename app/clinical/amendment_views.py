"""Render chart-wide or visit-linked amendments and record final decisions.

Enke might ask how repeated clicks are handled. A single-use form receipt
binds the save to the logged-in staff session and selected record.
"""

from datetime import timedelta

from django import forms
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from patients.registration_confirmation import claim_confirmation, issue_confirmation
from patients.views import PatientSearchExceptionFilter

from . import amendments, chart, chart_actions, visit_notes
from .chart_views import _response, chart_context
from .list_forms import ClinicalText
from .vitals import VitalsInvalid, VitalsUnavailable

_OBJECT = "Amendment"
_CHART_ROLES = visit_notes.READ_ALIASES


class AmendmentForm(forms.Form):
    target_description = ClinicalText(label="What does the patient want corrected?", max_length=200)
    requested_by = ClinicalText(label="Requested by", help_text="Patient or authorized representative", max_length=100)
    requested_on = forms.DateField(label="Date received", widget=forms.DateInput(attrs={"type": "date"}))
    decision = forms.ChoiceField(
        choices=amendments.DECISIONS, widget=forms.RadioSelect, initial="Accepted",
        error_messages={"invalid_choice": "Choose Accept or Deny."},
    )
    amendment_text = ClinicalText(label="What the patient asks to change", max_length=2000,
                                  help_text="Include the reason the patient gave, if any.",
                                  widget=forms.Textarea(attrs={"rows": 4}))
    denial_reason = forms.ChoiceField(
        label="Denial ground", required=False, choices=[("", "Choose if denying"), *amendments.DENIAL_GROUNDS.items()],
        help_text="Choose the applicable ground under 45 CFR § 164.526(a)(2) for a denied request.",
        error_messages={"invalid_choice": "Choose a listed denial ground."},
    )

    @sensitive_variables()
    def clean(self):
        data = super().clean()
        if "denial_reason" in data:
            if data.get("decision") == "Denied" and not data["denial_reason"]:
                self.add_error("denial_reason", "Choose a denial ground.")
            elif data.get("decision") == "Accepted" and data["denial_reason"]:
                self.add_error("denial_reason", "Clear the denial ground for an accepted amendment.")
        return data


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_variables()
def chart_amendments(request, handle):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    roles = amendments.RECORD_ALIASES if request.method == "POST" else _CHART_ROLES
    patient_id, denial = chart_actions.selected(request, handle, roles, _OBJECT)
    if denial is not None:
        return denial
    try:
        return render_amendments(request, handle, patient_id)
    except chart_actions.FAILURES as error:
        return chart_actions.failure(error)


@sensitive_variables()
def render_amendments(request, handle, patient_id, *, visit=None, encounter_id=None):
    actor = request.user
    can_record = actor.role_code in amendments.RECORD_ALIASES
    target_url = reverse("patients:chart_amendments", args=[handle])
    if visit is not None:
        target_url = reverse("patients:visit_note", args=[handle, visit])
    receipt_details = {"action": "record_amendment", "patient": patient_id, "encounter": encounter_id}
    form = None
    status = 200
    if request.method == "POST":
        form = AmendmentForm(request.POST)
        status = 400
        if form.is_valid():
            if not claim_confirmation(request.POST.get("receipt"), actor.pk, request.session.session_key, receipt_details):
                return _response("This form has expired or was already submitted. Reopen the record to check.", 409)
            try:
                amendments.record_amendment(actor, patient_id=patient_id, encounter_id=encounter_id, **form.cleaned_data)
            except VitalsInvalid:
                form.add_error(None, "Check the request fields. The request date must be today at the practice or earlier.")
            else:
                return redirect(target_url)
    elif can_record:
        form = AmendmentForm()

    encounter = visit_notes.read_encounter(actor, patient_id, encounter_id) if visit is not None else None
    back_url = target_url if visit is not None else reverse("patients:chart_summary", args=[handle])
    projection = chart.read_chart(actor, patient_id=patient_id)
    context = chart_context(request, handle, "visits" if visit is not None else "summary", projection)
    context["title"] = "Amendments"
    if visit is None:
        context["amendments"] = [row for row in amendments.list_amendments(actor, patient_id) if row["EncounterId"] is None]

    receipt = None
    if can_record and request.method != "HEAD":
        receipt = issue_confirmation(actor.pk, request.session.session_key, receipt_details, ttl=timedelta(minutes=30))
        if receipt is None:
            raise VitalsUnavailable
    return render(request, "patients/chart/amendment.html", {
        **context, "form": form, "receipt": receipt, "encounter": encounter, "back_url": back_url,
    }, status=status)
