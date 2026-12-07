"""Validate the fixed reason selected when confirming a duplicate warning."""

from django import forms

from .registration import RegistrationOverrideReason


class RegistrationOverrideForm(forms.Form):
    reason = forms.TypedChoiceField(
        label="Reason for registering a separate patient",
        choices=[("", "Choose a reason"), *((reason.name, reason.value) for reason in RegistrationOverrideReason)],
        coerce=RegistrationOverrideReason.__getitem__,
        error_messages={"invalid_choice": "Choose an approved override reason."},
    )
