"""Practice Manager settings form and its audited HTTP entry point."""

from django import forms
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.validators import RegexValidator
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from . import practice_settings as settings_service
from .audit import AuthAuditUnavailable, require_security_event
from .staff_admin_views import StaffAdminExceptionFilter

_TIME_ZONES = {
    "Eastern Standard Time": "Eastern Time (US & Canada)",
    "Central Standard Time": "Central Time (US & Canada)",
    "Mountain Standard Time": "Mountain Time (US & Canada)",
    "Pacific Standard Time": "Pacific Time (US & Canada)",
}


class PracticeSettingsForm(forms.Form):
    PracticeName = forms.CharField(
        label="Practice name", max_length=120,
        help_text="The name of your practice. The app is called DB Lab 2.",
    )
    TimeZone = forms.ChoiceField(label="Time zone")
    OfficeOpen = forms.TimeField(
        label="Office opens", input_formats=["%H:%M"],
        help_text="Used for the after-hours flag.",
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time", "step": "60"}),
    )
    OfficeClose = forms.TimeField(
        label="Office closes", input_formats=["%H:%M"],
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time", "step": "60"}),
    )
    BpGoalSystolic = forms.IntegerField(
        label="BP goal, systolic", min_value=90, max_value=200, help_text="mmHg",
    )
    BpGoalDiastolic = forms.IntegerField(
        label="BP goal, diastolic", min_value=50, max_value=130, help_text="mmHg",
    )
    FollowUpMonths = forms.IntegerField(
        label="Follow-up due after", min_value=1, max_value=24, help_text="Months without a visit (1–24)",
    )
    version = forms.CharField(
        widget=forms.HiddenInput, validators=[RegexValidator(r"\A[0-9a-fA-F]{64}\Z", "Reload the settings before saving.")],
    )

    def __init__(self, *args, zones, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["TimeZone"].choices = [(zone, _TIME_ZONES.get(zone, zone)) for zone in zones]

    def clean(self):
        data = super().clean()
        opens, closes = data.get("OfficeOpen"), data.get("OfficeClose")
        if opens is not None and closes is not None and opens >= closes:
            self.add_error("OfficeClose", "Choose a time after opening.")
        systolic, diastolic = data.get("BpGoalSystolic"), data.get("BpGoalDiastolic")
        if systolic is not None and diastolic is not None and systolic <= diastolic:
            self.add_error("BpGoalDiastolic", "Enter a goal below the systolic goal.")
        return data


def _failure(message, status):
    return HttpResponse(message, status=status, content_type="text/plain; charset=utf-8")


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def practice_settings_page(request):
    request.exception_reporter_filter = StaffAdminExceptionFilter()
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("practice_settings"), reverse("account_login"))
    try:
        return _settings_page(request)
    except settings_service.SettingsRoleDenied:
        try:
            require_security_event(request, "AccessDenied", "Denied", user=request.user, object_type="PracticeSettings")
        except AuthAuditUnavailable:
            return _failure("Practice settings are temporarily unavailable.", 503)
        return _failure("Only a Practice Manager can access practice settings.", 403)
    except settings_service.SettingsDenied:
        return _failure("Only a Practice Manager can access practice settings.", 403)
    except settings_service.SettingsStale:
        return _failure("Settings changed since you opened them. Reload the page and try again.", 409)
    except settings_service.SettingsUnavailable:
        return _failure("Practice settings are temporarily unavailable.", 503)


@sensitive_variables()
def _settings_page(request):
    snapshot = settings_service.read_settings(request.user)
    form = PracticeSettingsForm(
        request.POST if request.method == "POST" else None, zones=snapshot.zones,
        initial={**snapshot.values, "version": snapshot.version.hex()},
    )
    if form.is_bound:
        if form.is_valid():
            try:
                settings_service.save_settings(
                    request.user, version=bytes.fromhex(form.cleaned_data["version"]),
                    values={key: form.cleaned_data[key] for key in settings_service.LABELS},
                )
            except settings_service.SettingsInvalid:
                return _failure("Check the practice name, time zone, hours, and goals, then try again.", 400)
            else:
                messages.success(request, "Practice settings saved.")
                return redirect("practice_settings")
        return _failure("Check the practice name, time zone, hours, and goals, then try again.", 400)
    changes = [
        (settings_service.LABELS[key], previous, current, changed_at, author)
        for key, previous, current, changed_at, author in snapshot.changes
    ]
    return render(request, "accounts/practice_settings.html", {
        "form": form, "providers": snapshot.providers, "changes": changes,
    })
