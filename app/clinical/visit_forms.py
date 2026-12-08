"""Inputs for the visit note and its confirmation steps."""

from django import forms

from .list_forms import ClinicalText, RowVersion
from .problem_forms import DiagnosisSelection


class EncounterSelection(forms.Form):
    encounter_id = forms.IntegerField(min_value=1, max_value=2_147_483_647, widget=forms.HiddenInput)


class NoteForm(forms.Form):
    row_version = RowVersion(required=False)
    note = ClinicalText(
        label="Visit note", required=False, help_text="History, exam and findings",
        widget=forms.Textarea(attrs={"rows": 5}),
    )
    assessment = ClinicalText(required=False, widget=forms.Textarea(attrs={"rows": 5}))
    plan = ClinicalText(required=False, widget=forms.Textarea(attrs={"rows": 5}))


class SignForm(forms.Form):
    row_version = RowVersion()


class DiagnosisForm(DiagnosisSelection):
    sequence = forms.IntegerField(label="Position", min_value=1, max_value=12)
    reason = ClinicalText(
        label="Reason for change", max_length=200, required=False, help_text="Required for signed visits.",
    )


class MarkDiagnosisForm(DiagnosisSelection):
    diagnosis_code = ClinicalText(max_length=8, widget=forms.HiddenInput)
    reason = ClinicalText(max_length=200, widget=forms.Textarea(attrs={"rows": 3}))


class AddendumForm(forms.Form):
    text = ClinicalText(
        label="Addendum", max_length=4000, widget=forms.Textarea(attrs={"rows": 5}),
        help_text="Up to 4,000 characters. The signed note stays locked.",
    )


class TakeoverForm(forms.Form):
    expected_provider = forms.IntegerField(min_value=1, max_value=2_147_483_647, widget=forms.HiddenInput)
    reason = ClinicalText(
        min_length=10, max_length=200, widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Use 10 to 200 characters. Leave health details out of the reason.",
    )
