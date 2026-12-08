"""Report filters. They arrive by CSRF-protected POST, never in the URL."""

from datetime import date

from django import forms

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
