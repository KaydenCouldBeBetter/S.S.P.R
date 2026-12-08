"""US-09 and US-10 Front Desk form validation.

What it does: checks typed input for contact updates, insurance saves and check-in against the widths
and CHECK constraints in database/11_clinical_tables.sql and the parameters of api.usp_Patient_UpdateContact,
api.usp_Insurance_Save and api.usp_Encounter_CheckIn. The contact form captures address and phone.
Its caller supplies the patient's full existing name from the audited record when saving.

Why this approach: plain Django forms with no database or service calls, so they run in isolation. SQL stays
the authority for anything that needs a lookup (payer exists, provider is active, rank conflict, duplicate
check-in). Error messages are fixed text and never repeat what was typed.

Enke might ask: "If the form passes, can SQL still refuse?" Yes. The form only catches malformed input early;
the procedures re-check everything and own the access rules.
"""

import re
from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.utils import timezone

from .front_desk import CANCELLATION_REASONS, IDENTITY_REASONS, SEX_CHOICES

_INT_MAX = 2**31 - 1  # SQL int
_ASCII_DIGITS = re.compile(r"[0-9]+", re.ASCII)
_ROW_VERSION = re.compile(r"[0-9A-Fa-f]{16}", re.ASCII)


def encode_row_version(value):
    """Turn the binary(8) row version from SQL into the 16-character hex token a form carries."""
    if isinstance(value, str):
        return value
    raw = bytes(value)
    if len(raw) != 8:
        raise ValueError("A row version is exactly 8 bytes.")
    return raw.hex().upper()


def _utf16_units(text):
    # SQL Server nvarchar widths count UTF-16 code units, so characters outside the BMP count twice.
    return sum(2 if ord(ch) > 0xFFFF else 1 for ch in text)


class _MaxUnits:
    def __init__(self, limit):
        self.limit = limit

    def __call__(self, value):
        if _utf16_units(value) > self.limit:
            raise ValidationError(f"Use {self.limit} characters or fewer.", code="max_length")

    def __eq__(self, other):
        return isinstance(other, _MaxUnits) and other.limit == self.limit


def _single_line(value):
    if any(ord(ch) < 32 or 127 <= ord(ch) < 160 for ch in value):
        raise ValidationError("Remove line breaks and control characters.", code="control_characters")


class _TextField(forms.CharField):
    """Optional text becomes None (SQL NULL); the limit is the column width in SQL units."""

    def __init__(self, *, limit, required=True, **kwargs):
        validators = [_MaxUnits(limit), _single_line]
        kwargs.setdefault("empty_value", None if not required else "")
        self.limit = limit
        super().__init__(required=required, validators=validators, **kwargs)

    def widget_attrs(self, widget):
        attrs = super().widget_attrs(widget)
        attrs["maxlength"] = str(self.limit)  # browsers count UTF-16 units too
        return attrs


class _IdField(forms.IntegerField):
    """A positive SQL int typed as ASCII digits only."""

    def __init__(self, **kwargs):
        super().__init__(min_value=1, max_value=_INT_MAX, **kwargs)

    def to_python(self, value):
        if isinstance(value, str) and value.strip() and not _ASCII_DIGITS.fullmatch(value.strip()):
            raise ValidationError(self.error_messages["invalid"], code="invalid")
        return super().to_python(value)


class RowVersionField(forms.CharField):
    """Carries a binary(8) row version as 16 hex characters and cleans back to the same 8 bytes."""

    default_error_messages = {"invalid": "The record version is not valid. Reload the record and try again."}

    def __init__(self, **kwargs):
        kwargs.setdefault("strip", True)
        super().__init__(**kwargs)

    def prepare_value(self, value):
        if isinstance(value, (bytes, bytearray, memoryview)):
            return encode_row_version(value)
        return value

    def to_python(self, value):
        value = super().to_python(value)
        if value in self.empty_values:
            return None
        if not _ROW_VERSION.fullmatch(value):
            raise ValidationError(self.error_messages["invalid"], code="invalid")
        return bytes.fromhex(value)


class FrontDeskContactForm(forms.Form):
    """Address and phone for api.usp_Patient_UpdateContact (names come from the audited record)."""

    row_version = RowVersionField(widget=forms.HiddenInput)
    address_line1 = _TextField(limit=100, label="Address line 1")
    address_line2 = _TextField(limit=100, label="Address line 2", required=False)
    city = _TextField(limit=60, label="City")
    state_code = forms.CharField(
        label="State",
        widget=forms.TextInput(attrs={"pattern": "[A-Za-z]{2}", "maxlength": "2"}),
        validators=[RegexValidator(r"\A[A-Za-z]{2}\Z", "Enter the two-letter state code.", flags=re.ASCII)],
    )
    postal_code = forms.CharField(
        label="ZIP code",
        widget=forms.TextInput(attrs={"pattern": "[0-9]{5}(-[0-9]{4})?", "maxlength": "10"}),
        validators=[
            RegexValidator(
                r"\A[0-9]{5}(-[0-9]{4})?\Z", "Enter a ZIP code like 12345 or 12345-6789.", flags=re.ASCII
            )
        ],
    )
    phone = forms.CharField(
        label="Phone number",
        help_text="Enter 10 digits.",
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "numeric", "pattern": "[0-9]{10}", "maxlength": "10"}),
        validators=[RegexValidator(r"\A[0-9]{10}\Z", "Enter a 10-digit phone number.", flags=re.ASCII)],
    )
    change_reason = _TextField(limit=200, label="Reason for change", required=False)

    def clean_state_code(self):
        # CK_Patient_StateCode uses a binary collation, so SQL only accepts upper case.
        return self.cleaned_data["state_code"].upper()


class FrontDeskInsuranceForm(forms.Form):
    """Add or update a plan for api.usp_Insurance_Save. A missing insurance_id means add.

    The payer ID is only checked for shape; SQL checks it exists. Rank conflicts are also SQL's check.
    SQL has no rule tying is_active to end_date, so none is invented here.
    """

    SUBSCRIBER_RELATIONSHIPS = ("Self", "Spouse", "Child", "Other")  # CK_PatientInsurance_Relationship
    COVERAGE_RANKS = (1, 2)  # CK_PatientInsurance_Rank

    insurance_id = _IdField(required=False, widget=forms.HiddenInput)
    payer_id = _IdField(label="Payer")
    # The service checks whether these fit varchar(30) in the database's encoding.
    member_id = _TextField(limit=30, label="Member ID")
    group_number = _TextField(limit=30, label="Group number", required=False)
    subscriber_relationship = forms.ChoiceField(
        label="Relationship to subscriber", choices=[(c, c) for c in SUBSCRIBER_RELATIONSHIPS]
    )
    coverage_rank = forms.TypedChoiceField(
        label="Coverage rank",
        choices=[(str(r), str(r)) for r in COVERAGE_RANKS],
        coerce=int,
    )
    effective_date = forms.DateField(
        label="Effective date",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    end_date = forms.DateField(
        label="End date",
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    # An unchecked box means inactive, as Django checkboxes always do; a view that adds a plan should start it checked.
    is_active = forms.BooleanField(label="Active", required=False, initial=True)
    change_reason = _TextField(limit=200, label="Reason for change", required=False)

    def clean(self):
        cleaned = super().clean()
        effective, end = cleaned.get("effective_date"), cleaned.get("end_date")
        if effective and end and end < effective:  # CK_PatientInsurance_Dates
            self.add_error("end_date", "The end date cannot be before the effective date.")
        return cleaned


class FrontDeskCheckInForm(forms.Form):
    """Typed provider ID for api.usp_Encounter_CheckIn. SQL checks the provider exists and is active."""

    provider_id = _IdField(label="Provider ID")


class IdentityCorrectionForm(forms.Form):
    row_version = RowVersionField(widget=forms.HiddenInput)
    date_of_birth = forms.DateField(
        label="Correct date of birth", required=False, widget=forms.DateInput(attrs={"type": "date"}),
    )
    sex_at_birth = forms.ChoiceField(
        label="Correct sex assigned at birth", required=False, widget=forms.RadioSelect,
        choices=[("", "Keep current value"), *SEX_CHOICES],
    )
    change_reason = forms.ChoiceField(
        label="How did you confirm it?", choices=IDENTITY_REASONS, widget=forms.RadioSelect,
    )

    def clean(self):
        data = super().clean()
        dob = data.get("date_of_birth")
        data["sex_at_birth"] = data.get("sex_at_birth") or None
        if dob and not date(1900, 1, 1) <= dob <= timezone.now().date():
            self.add_error("date_of_birth", "Enter a date of birth between 1900 and today.")
        if not self.errors and not dob and not data["sex_at_birth"]:
            raise ValidationError("Enter a date of birth or choose a sex.")
        return data


class CancelCheckInForm(forms.Form):
    encounter_id = _IdField(label="Check-in", widget=forms.Select)
    change_reason = forms.ChoiceField(
        label="Why are you cancelling?", choices=CANCELLATION_REASONS, widget=forms.RadioSelect,
    )
