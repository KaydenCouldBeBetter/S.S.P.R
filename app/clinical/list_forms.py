"""Form fields match the clinical list procedure limits."""

import re
from decimal import Decimal

from django import forms
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables


class ClinicalText(forms.CharField):
    @sensitive_variables()
    def clean(self, value):
        value = super().clean(value)
        if self.max_length:
            try:
                fits = len(value.encode("utf-16-le")) <= self.max_length * 2
            except UnicodeEncodeError:
                fits = False
            if not fits:
                raise forms.ValidationError("Shorten this field.")
        return value or None


class RowVersion(forms.CharField):
    widget = forms.HiddenInput

    def clean(self, value):
        value = super().clean(value)
        if not value:
            return None
        if not re.fullmatch(r"[a-fA-F0-9]{16}", value):
            raise forms.ValidationError("Reload the record and try again.")
        return bytes.fromhex(value)


class OptionalDate(forms.DateField):
    def __init__(self, **kwargs):
        super().__init__(required=False, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}), **kwargs)


class NoFutureDate(OptionalDate):
    @sensitive_variables()
    def clean(self, value):
        value = super().clean(value)
        if value and value > timezone.localdate():
            raise forms.ValidationError("Use today's date or an earlier date.")
        return value


def choices(*values):
    return [(value, value) for value in values]


class RecordSelection(forms.Form):
    record_id = forms.IntegerField(min_value=1, max_value=2_147_483_647, widget=forms.HiddenInput)


class ListEdit(forms.Form):
    row_version = RowVersion(required=False)
    change_reason = ClinicalText(label="Reason for change", max_length=200, required=False)

    def __init__(self, *args, record=None, **kwargs):
        self.record = record
        super().__init__(*args, **kwargs)
        if record is None:
            self.fields.pop("row_version")
            self.fields.pop("status", None)
        else:
            self.fields["row_version"].required = True
            self.fields["change_reason"].required = True
            self.initial["row_version"] = bytes(record["RowVer"]).hex()
        self.order_fields([name for name in self.fields if name != "change_reason"] + ["change_reason"])


class MedicationForm(ListEdit):
    drug_name = ClinicalText(label="Medication", max_length=200)
    dose_amount = forms.DecimalField(min_value=Decimal("0.001"), max_digits=9, decimal_places=3)
    dose_unit = forms.ChoiceField(choices=choices("mg", "mcg", "g", "mL", "units", "puff", "tablet", "capsule", "drop", "patch"))
    route = forms.ChoiceField(choices=choices("Oral", "Topical", "Inhaled", "Subcutaneous", "Intramuscular", "Ophthalmic", "Otic", "Nasal", "Transdermal", "Other"))
    frequency = ClinicalText(label="How often", max_length=50)
    start_date = NoFutureDate()
    end_date = OptionalDate()
    outside_prescriber = ClinicalText(max_length=100, required=False)
    status = forms.ChoiceField(choices=choices("Active", "Discontinued", "EnteredInError"))

    @sensitive_variables()
    def clean(self):
        data = super().clean()
        start, end = data.get("start_date"), data.get("end_date")
        if start and end and start > end:
            self.add_error("end_date", "End date must be on or after the start date.")
        return data


class AllergyForm(ListEdit):
    allergen = ClinicalText(max_length=100)
    allergen_type = forms.ChoiceField(label="Type", choices=choices("Drug", "Food", "Environmental", "Other"))
    reaction = ClinicalText(max_length=200)
    severity = forms.ChoiceField(choices=choices("Mild", "Moderate", "Severe"), widget=forms.RadioSelect)
    onset_date = NoFutureDate(label="Since")
    status = forms.ChoiceField(choices=choices("Active", "Inactive", "EnteredInError"))


class ReviewForm(forms.Form):
    encounter_id = forms.IntegerField(min_value=1, max_value=2_147_483_647, required=False)
