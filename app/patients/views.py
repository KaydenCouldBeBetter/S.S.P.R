"""US-07 staff patient search. The service calls SQL Server for access and auditing.

Why POST? Search criteria belong in the request body so the page URL stays fixed.
Enke might ask when results can display. The procedure commits the search audit before returning rows.
"""

from django.contrib.auth.views import redirect_to_login
from django.shortcuts import render
from django.urls import reverse
from django.views.debug import SafeExceptionReporterFilter
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from accounts.models import Role

from . import service
from .forms import PatientSearchForm


class PatientSearchExceptionFilter(SafeExceptionReporterFilter):
    def get_safe_cookies(self, request):
        if request is not None and self.is_active(request):
            return dict.fromkeys(request.COOKIES, self.cleansed_substitute)
        return super().get_safe_cookies(request)

    def get_traceback_frame_variables(self, request, tb_frame):
        if self.is_active(request):
            # Patient rows can also appear in template and framework stack frames.
            return [(name, self.cleansed_substitute) for name in tb_frame.f_locals]
        return super().get_traceback_frame_variables(request, tb_frame)


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def patient_search(request):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("patients:search"), reverse("account_login"))

    form = PatientSearchForm()
    results = None
    error = None
    status = 200

    if request.method == "POST":
        form = PatientSearchForm(request.POST)
        if form.is_valid():
            try:
                results = service.search_patients(request.user, **form.cleaned_data)
            except service.PatientSearchDenied as refusal:
                error = "You do not have access to patient search."
                status = 403
                if isinstance(refusal, service.PatientSearchRoleDenied):
                    try:
                        service.audit_web_role_denial(request.user)
                    except service.PatientSearchUnavailable:
                        error = "Patient search is temporarily unavailable. Try again later."
                        status = 503
            except service.PatientSearchInvalid:
                error = "Check the search fields and try again."
                status = 400
            except service.PatientSearchUnavailable:
                error = "Patient search is temporarily unavailable. Try again later."
                status = 503
        else:
            status = 400

    return render(
        request,
        "patients/search.html",
        {"form": form, "results": results, "error": error,
         "can_open_front_desk": request.user.role_code == Role.FRONT_DESK,
         "can_open_rooming": request.user.role_code in (Role.MEDICAL_ASSISTANT, Role.NURSE, Role.PROVIDER)},
        status=status,
    )
