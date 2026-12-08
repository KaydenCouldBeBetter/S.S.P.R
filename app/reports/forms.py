"""Report filters. They arrive by CSRF-protected POST, never in the URL."""

from datetime import date

from django import forms
from django.core.validators import RegexValidator

from accounts.models import Role, StaffUser

from .service import SECURITY_EVENT_TYPES

EVENT_LABELS = {
    "SignInFailed": "Failed sign-in",
    "Lockout": "Account locked",
    "MfaEnrolled": "Authenticator set up",
    "AccountCreated": "Account created",
    "AccountDisabled": "Account disabled",
    "AccountChanged": "Account changed",
    "PasswordReset": "Password reset",
    "BreakGlass": "Emergency access",
    "AccessDenied": "Access denied",
}


def staff_label(user):
    """Display name from the staff account, for example "Diaz, Sam, MD"."""
    name = ", ".join(part for part in (user.last_name, user.first_name) if part) or user.username
    if user.credentials:
        name = f"{name}, {user.credentials}"
    return name if user.is_active else f"{name} (disabled)"


def provider_choices():
    """Providers from the staff accounts, including disabled ones whose visits stay on reports."""
    providers = StaffUser.objects.using("default").filter(role_code=Role.PROVIDER).only(
        "pk", "username", "first_name", "last_name", "credentials", "is_active",
    ).order_by("last_name", "first_name", "username")
    return [("", "All providers"), *((user.pk, staff_label(user)) for user in providers)]


# SQL adds a day or a month to report dates, so keep them well inside the date type's range.
EARLIEST_DATE = date(2000, 1, 1)
LATEST_DATE = date(2099, 12, 31)
DATE_BOUNDS_MESSAGE = "Enter a date from 2000 to 2099."


def date_bounds(value):
    if value is not None and not EARLIEST_DATE <= value <= LATEST_DATE:
        raise forms.ValidationError(DATE_BOUNDS_MESSAGE)


def _date_field(label):
    return forms.DateField(
        label=label,
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        validators=[date_bounds],
    )


class DateRangeForm(forms.Form):
    from_date = _date_field("From")
    to_date = _date_field("To")
    max_days = 2200
    range_message = "Choose a date range of up to six years."

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("from_date"), cleaned.get("to_date")
        if start and end:
            if start > end:
                self.add_error("to_date", "To must be on or after From.")
            elif (end - start).days > self.max_days:
                self.add_error("to_date", self.range_message)
        return cleaned


class ProviderFilterMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["provider_id"] = forms.TypedChoiceField(
            label="Provider", required=False, coerce=int, empty_value=None, choices=provider_choices(),
            error_messages={"invalid_choice": "Choose a provider from the list."},
        )


class BillingEncountersForm(ProviderFilterMixin, DateRangeForm):
    max_days = 92
    range_message = "Choose a date range of up to three months."


class SecurityEventsForm(DateRangeForm):
    event_type = forms.TypedChoiceField(
        label="Event type",
        required=False,
        empty_value=None,
        choices=[("", "All events"), *((value, EVENT_LABELS[value]) for value in SECURITY_EVENT_TYPES)],
        error_messages={"invalid_choice": "Choose an event type from the list."},
    )


def staff_choices():
    """Every staff account, including disabled ones, for RPT-7."""
    labels = dict(Role.choices)
    accounts = StaffUser.objects.using("default").only(
        "pk", "username", "first_name", "last_name", "credentials", "is_active", "role_code",
    ).order_by("last_name", "first_name", "username")
    return [("", "Choose a staff member"), *(
        (user.pk, f"{staff_label(user)} – {labels.get(user.role_code, user.role_code)}") for user in accounts
    )]


class FollowUpForm(ProviderFilterMixin, forms.Form):
    diagnosis_code = forms.CharField(
        label="Problem code", required=False, empty_value=None, max_length=8,
        help_text="Blank: all chronic problems. Example: I10",
        validators=[RegexValidator(r"\A[A-Za-z0-9.]{3,8}\Z", "Enter a diagnosis code such as I10.")],
    )
    months = forms.IntegerField(
        label="No visit for (months)", required=False, min_value=1, max_value=60,
        help_text="Blank: the practice setting.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["provider_id"].label = "Last seen by"

    def clean_diagnosis_code(self):
        code = self.cleaned_data["diagnosis_code"]
        return code.upper() if code else code


class BloodPressureForm(ProviderFilterMixin, forms.Form):
    goal_systolic = forms.IntegerField(
        label="Systolic goal (mmHg)", required=False, min_value=90, max_value=200,
        help_text="Blank: the practice goal.",
    )
    goal_diastolic = forms.IntegerField(
        label="Diastolic goal (mmHg)", required=False, min_value=50, max_value=130,
        help_text="Blank: the practice goal.",
    )


class MissingCodesForm(ProviderFilterMixin, DateRangeForm):
    max_days = 1100
    range_message = "Choose a date range of up to three years."


class MonthField(forms.DateField):
    input_formats = ["%Y-%m"]
    widget = forms.DateInput(format="%Y-%m", attrs={"type": "month"})
    default_validators = [date_bounds]


class VisitVolumeForm(ProviderFilterMixin, forms.Form):
    from_month = MonthField(label="From month", required=False, help_text="Blank: 11 months before To.")
    to_month = MonthField(label="To month", required=False, help_text="Blank: this month.")

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("from_month"), cleaned.get("to_month")
        if start and end:
            if start > end:
                self.add_error("to_month", "To month must be on or after From month.")
            elif (end.year - start.year) * 12 + end.month - start.month > 35:
                self.add_error("to_month", "Choose a range of up to 36 months.")
        return cleaned


class AccessByUserForm(DateRangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields = {
            "staff_user_id": forms.TypedChoiceField(
                label="Staff member", coerce=int, choices=staff_choices(),
                error_messages={"required": "Choose a staff member.",
                                "invalid_choice": "Choose a staff member from the list."},
            ),
            **self.fields,
        }


class PatientLookupForm(forms.Form):
    last_name_prefix = forms.CharField(
        label="Last name", max_length=60, help_text="At least the first two letters.",
        error_messages={"required": "Enter the start of the last name."},
    )
    date_of_birth = forms.DateField(
        label="Date of birth", input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        error_messages={"required": "Enter the date of birth."},
    )

    def clean_last_name_prefix(self):
        prefix = self.cleaned_data["last_name_prefix"].strip()
        if len(prefix) < 2:
            raise forms.ValidationError("Enter at least two letters of the last name.")
        if len(prefix.encode("utf-16-le")) > 120:
            raise forms.ValidationError("The last name is too long.")
        return prefix


class ExportForm(forms.Form):
    request_received = forms.DateField(
        label="Request received (optional)", required=False, input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        help_text="Shows the 30-day response deadline on the record. It is not saved.",
        validators=[date_bounds],
    )
