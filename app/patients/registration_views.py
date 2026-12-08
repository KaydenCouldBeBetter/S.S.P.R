"""US-08 registration and duplicate confirmation for Front Desk staff."""

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db import Error
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import front_desk_selection, registration
from .registration_confirmation import claim_confirmation, issue_confirmation
from .registration_forms import RegistrationForm, RegistrationOverrideForm
from .views import PatientSearchExceptionFilter


def _response(message, status):
    return HttpResponse(message, status=status, content_type="text/plain; charset=utf-8")


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def patient_registration(request):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    if not request.user.is_authenticated:
        return redirect_to_login(request.path, reverse("account_login"))

    data = request.POST if request.method == "POST" else None
    action = data.get("action") if data is not None else None
    form = RegistrationForm(data)
    override = RegistrationOverrideForm(data if action == "confirm" else None)
    token = None
    matches = ()
    status = 200

    try:
        staff_id = registration.require_registration_actor(request.user)
        if data is not None:
            if action not in ("review", "confirm"):
                return _response("Choose a registration action.", 400)
            if not form.is_valid():
                status = 400
            else:
                reason = None
                details = form.cleaned_data
                if action == "confirm":
                    if not override.is_valid():
                        form.add_error(None, "Choose an approved reason after reviewing the matches.")
                        status = 400
                    elif not claim_confirmation(data.get("confirmation"), staff_id, request.session.session_key, details):
                        form.add_error(None, "The confirmation was already used, expired, or the details changed. Review the record before retrying.")
                        status = 409
                    else:
                        reason = override.cleaned_data["reason"]

                if status == 200:
                    result = registration.register_patient(request.user, **details, override_reason=reason)
                    if isinstance(result, registration.RegisteredPatient):
                        messages.success(request, "Patient registered.")
                        handle = front_desk_selection.select_patient(request.session, result.patient_id)
                        return redirect("patients:front_desk", handle=handle)
                    matches = result.matches
                    token = issue_confirmation(staff_id, request.session.session_key, details)
                    if token is None:
                        return _response("Sign in again to confirm a duplicate warning.", 409)
    except registration.PatientRegistrationRoleDenied:
        try:
            registration.audit_registration_role_denial(request.user)
        except registration.PatientRegistrationUnavailable:
            return _response("Patient registration is temporarily unavailable.", 503)
        return _response("You do not have access to patient registration.", 403)
    except registration.PatientRegistrationDenied:
        return _response("You do not have access to patient registration.", 403)
    except registration.PatientRegistrationInvalid:
        form.add_error(None, "Check the registration fields.")
        status = 400
    except (registration.PatientRegistrationUnavailable, Error):
        return _response("Patient registration is temporarily unavailable.", 503)

    return render(request, "patients/registration.html", {
        "form": form, "override": override, "confirmation": token, "matches": matches,
    }, status=status)
