"""Raise or resolve a flag in the patient workspace.

Enke might ask why the patient never appears in a link. The shared chart handle
ties each request to the patient already selected in that staff session.
"""

from django import forms
from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST

from patients.views import PatientSearchExceptionFilter

from . import chart, chart_actions, flags, vitals
from .chart_views import chart_context

_OBJECT = "ReconciliationFlag"
_SOURCES = {
    "patients:chart_summary": ("summary", "summary", None),
    "patients:rooming": ("summary", "rooming", None),
    "patients:medications": ("medications", "medications", "Medication"),
    "patients:allergies": ("allergies", "allergies", "Allergy"),
}


class FlagNoteField(forms.CharField):
    @sensitive_variables()
    def clean(self, value):
        value = super().clean(value)
        try:
            return flags.clean_note(value)
        except vitals.VitalsInvalid:
            raise forms.ValidationError("Enter a note of up to 500 characters.") from None


class RaiseFlagForm(forms.Form):
    flag_type = forms.ChoiceField(
        label="What’s different?", choices=flags.FLAG_TYPES, widget=forms.RadioSelect,
        error_messages={"invalid_choice": "Choose Medication or Allergy."},
    )
    item = forms.ChoiceField(label="Linked item (optional)", required=False)
    note = FlagNoteField(label="What the patient reports", max_length=flags.NOTE_LIMIT, widget=forms.Textarea(attrs={"rows": 4}))

    @sensitive_variables()
    def __init__(self, *args, projection, visits=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item"].choices = [
            ("", "No item on the list"),
            ("Medications", [
                (f'Medication:{item["MedicationId"]}',
                 f'{item["DrugName"]} {item["DoseAmount"].normalize():f} {item["DoseUnit"]} {item["Route"]}, {item["Frequency"]}')
                for item in projection["medications"]
            ]),
            ("Allergies", [(f'Allergy:{item["AllergyId"]}', item["Allergen"]) for item in projection["allergies"]]),
        ]
        self.fields["item"].error_messages["invalid_choice"] = "Choose an item from this patient’s list."
        if visits:
            self.fields["encounter_id"] = forms.TypedChoiceField(
                label="Encounter (optional)", coerce=int, empty_value=None, required=False,
                choices=[("", "No encounter")] + [
                    (visit["EncounterId"], f'{visit["CheckInAt"]:%m/%d/%Y %H:%M} UTC · {visit["ProviderName"]}')
                    for visit in visits
                ],
                error_messages={"invalid_choice": "Choose an encounter from this patient’s list."},
            )

    @sensitive_variables()
    def clean(self):
        data = super().clean()
        if data.get("item"):
            kind, item_id = data["item"].split(":")
            if kind != data.get("flag_type"):
                self.add_error("item", "Choose an item that matches the flag type.")
            else:
                data["medication_id" if kind == "Medication" else "allergy_id"] = int(item_id)
        data.pop("item", None)
        return data


class ResolveFlagForm(forms.Form):
    flag_id = forms.IntegerField(min_value=1, max_value=2_147_483_647)
    resolution_note = FlagNoteField(max_length=flags.NOTE_LIMIT)


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_variables()
def raise_flag(request, handle, source):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    patient_id, denial = chart_actions.selected(request, handle, flags.RAISE_ROLES, _OBJECT)
    if denial is not None:
        return denial
    try:
        projection = chart.read_chart(request.user, patient_id=patient_id)
        section, return_label, initial_type = _SOURCES[source]
        visits = ()
        if source == "patients:rooming":
            _, visits = vitals.rooming_patient(request.user, patient_id=patient_id)
        form = RaiseFlagForm(
            request.POST if request.method == "POST" else None,
            initial={"flag_type": initial_type}, projection=projection, visits=visits,
        )
        status = 200
        if request.method == "POST":
            if form.is_valid():
                flags.raise_flag(request.user, patient_id=patient_id, **form.cleaned_data)
                messages.success(request, "Flag sent for review.")
                return redirect(source, handle=handle)
            status = 400
        return render(request, "patients/chart/raise_flag.html", {
            **chart_context(request, handle, section, projection),
            "title": "Flag a difference for review", "flag_form": form,
            "return_view": source, "return_label": return_label,
        }, status=status)
    except chart_actions.FAILURES as error:
        return chart_actions.failure(error)


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_POST
@sensitive_variables()
def resolve_flag(request, handle, source):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    patient_id, denial = chart_actions.selected(request, handle, flags.RESOLVE_ROLES, _OBJECT)
    if denial is not None:
        return denial
    form = ResolveFlagForm(request.POST)
    if not form.is_valid():
        return chart_actions.failure(vitals.VitalsInvalid())
    try:
        flags.resolve_flag(request.user, patient_id=patient_id, **form.cleaned_data)
    except vitals.VitalsNotFound:
        return chart_actions.refuse(request.user, _OBJECT, status=404, message="The selected flag was not found.")
    except chart_actions.FAILURES as error:
        return chart_actions.failure(error)
    messages.success(request, "Flag resolved.")
    return redirect(source, handle=handle)
