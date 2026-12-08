"""Validated inputs for clinical problem list actions."""

from django import forms
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from .list_forms import ClinicalText, NoFutureDate, RowVersion


class DiagnosisSearchForm(forms.Form):
    term = ClinicalText(
        label="Words or a code", max_length=50,
        widget=forms.TextInput(attrs={"placeholder": "e.g. asthma or J45", "autocomplete": "off"}),
    )


class ProblemDetails(forms.Form):
    onset_date = NoFutureDate(label="Since")
    comment = ClinicalText(max_length=200, required=False)


class AddProblemForm(ProblemDetails):
    diagnosis_code = forms.ChoiceField(label="Choose a diagnosis", widget=forms.RadioSelect)

    def __init__(self, *args, diagnoses=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["diagnosis_code"].choices = [
            (row["Code"], f'{row["Code"]} {row["Description"]}') for row in diagnoses
        ]
        self.order_fields(("diagnosis_code", "onset_date", "comment"))


class DiagnosisSelection(forms.Form):
    diagnosis_code = ClinicalText(max_length=8, label="Diagnosis code")


class EditProblemForm(ProblemDetails):
    row_version = RowVersion()


class ResolveProblemForm(forms.Form):
    row_version = RowVersion()
    resolved_date = NoFutureDate(label="Resolved on")
    change_reason = ClinicalText(max_length=200, required=False, label="Reason")

    def __init__(self, *args, onset_date=None, **kwargs):
        self.onset_date = onset_date
        super().__init__(*args, **kwargs)
        self.fields["resolved_date"].required = True
        self.initial.setdefault("resolved_date", timezone.localdate())

    @sensitive_variables()
    def clean_resolved_date(self):
        resolved_date = self.cleaned_data["resolved_date"]
        if self.onset_date and resolved_date < self.onset_date:
            raise forms.ValidationError("Resolved date must be on or after the onset date.")
        return resolved_date
