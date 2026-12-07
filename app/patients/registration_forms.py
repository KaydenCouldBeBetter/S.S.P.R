"""Validate the fixed reason selected when confirming a duplicate warning."""

from datetime import UTC, date, datetime

from django import forms

from .front_desk_forms import FrontDeskContactForm, _TextField
from .registration import RegistrationOverrideReason


class RegistrationOverrideForm(forms.Form):
    reason = forms.TypedChoiceField(
        label="Reason for registering a separate patient",
        choices=[("", "Choose a reason"), *((reason.name, reason.value) for reason in RegistrationOverrideReason)],
        coerce=RegistrationOverrideReason.__getitem__,
        error_messages={"invalid_choice": "Choose an approved override reason."},
    )


class RegistrationForm(FrontDeskContactForm):
    row_version = None
    change_reason = None

    first_name = _TextField(limit=50, label="First name")
    middle_name = _TextField(limit=50, label="Middle name", required=False)
    last_name = _TextField(limit=60, label="Last name")
    date_of_birth = forms.DateField(
        label="Date of birth",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "min": "1900-01-01"}),
    )
    sex_at_birth = forms.ChoiceField(
        label="Sex at birth",
        choices=[("", "Choose an option"), ("F", "Female"), ("M", "Male"), ("X", "X"), ("U", "Unknown")],
    )
    field_order = (
        "first_name", "middle_name", "last_name", "date_of_birth", "sex_at_birth",
        "address_line1", "address_line2", "city", "state_code", "postal_code", "phone",
    )

    def clean_date_of_birth(self):
        birth_date = self.cleaned_data["date_of_birth"]
        if not date(1900, 1, 1) <= birth_date <= datetime.now(UTC).date():
            raise forms.ValidationError("Choose a date of birth between 1900 and today.")
        return birth_date
