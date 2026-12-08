"""Role-based report pages (US-22 to US-26).

GET shows the filters. Run report is a CSRF-protected POST, so filters stay out of URLs and logs,
and a page load never writes a ReportRun row by itself.
Enke might ask what happens when a Nurse opens the billing URL. The view records an AccessDenied
event with the report code and returns 403 before any report procedure runs.
"""

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse, HttpResponseNotAllowed
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

from accounts.audit import client_ip
from accounts.models import Role
from patients.views import PatientSearchExceptionFilter

from . import service
from .billing_csv import billing_csv_response
from .forms import EVENT_LABELS, BillingEncountersForm, SecurityEventsForm

_DENIED = "You do not have access to this report."
_UNAVAILABLE = "Reports are temporarily unavailable. Try again later."
_ROLE_LABELS = dict(Role.choices)
_ALL_REPORT_ROLES = tuple({role for report in service.REPORTS for role in report.roles})


def _response(message, status):
    return HttpResponse(message, status=status, content_type="text/plain")


def _denial(request, roles, object_type):
    """None when the active user's role may continue; otherwise an audited refusal."""
    actor = request.user
    if not actor.is_authenticated:
        return redirect_to_login(request.path, reverse("account_login"))
    if actor.is_active:
        if actor.role_code in roles:
            return None
        try:
            service.audit_report_denial(actor, object_type, client_ip(request))
        except service.ReportUnavailable:
            return _response(_UNAVAILABLE, 503)
    return _response(_DENIED, 403)


def _failure(error):
    if isinstance(error, service.ReportDenied):
        return _response(_DENIED, 403)
    if isinstance(error, service.ReportNotFound):
        return _response("The selected record could not be found.", 404)
    if isinstance(error, service.ReportInvalid):
        return _response("Check the report filters and try again.", 400)
    return _response(_UNAVAILABLE, 503)


_METHODS = ("GET", "HEAD", "POST")


def _report_view(report):
    """Apply the shared private-page decorators and the audited role check for one report.

    The role check runs first, after sign-in and MFA, so a wrong-role request is refused and
    recorded even when its CSRF token or method is also wrong. CSRF is then enforced for the roles
    that may run the report.
    """
    def decorate(view):
        @csrf_protect
        def protected(request, *args, **kwargs):
            try:
                return view(request, *args, **kwargs)
            except (service.ReportDenied, service.ReportNotFound, service.ReportInvalid,
                    service.ReportUnavailable) as error:
                return _failure(error)

        # The middleware's CSRF check is deferred to csrf_protect above, after the role check.
        @csrf_exempt
        @never_cache
        @sensitive_post_parameters()
        @wraps(view)
        def guarded(request, *args, **kwargs):
            request.exception_reporter_filter = PatientSearchExceptionFilter()
            denial = _denial(request, report.roles, report.code)
            if denial is not None:
                return denial
            if request.method not in _METHODS:
                return HttpResponseNotAllowed(_METHODS)
            return protected(request, *args, **kwargs)

        return guarded
    return decorate


def _context(request, report, **extra):
    return {"report": report, "nav": "reports", **extra}


@csrf_exempt  # Read-only page; the role check comes before the method check.
@never_cache
def report_index(request):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    denial = _denial(request, _ALL_REPORT_ROLES, "Reports")
    if denial is not None:
        return denial
    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(("GET", "HEAD"))
    return render(request, "reports/index.html", {"reports": service.reports_for(request.user), "nav": "reports"})


@_report_view(service.BILLING_ENCOUNTERS)
def billing_encounters(request):
    report = service.BILLING_ENCOUNTERS
    if request.method != "POST":
        return render(request, "reports/billing_encounters.html", _context(request, report, form=BillingEncountersForm()))
    form = BillingEncountersForm(request.POST)
    if not form.is_valid():
        return render(request, "reports/billing_encounters.html", _context(request, report, form=form), status=400)
    filters = form.cleaned_data
    for_export = request.POST.get("action") == "csv"
    rows = service.billing_encounters(
        request.user, from_date=filters["from_date"], to_date=filters["to_date"],
        provider_id=filters["provider_id"], for_export=for_export, client_ip=client_ip(request),
    )
    if for_export:
        # The file comes from the rows of this request's audited Export, never a second read.
        return billing_csv_response(rows, from_date=filters["from_date"], to_date=filters["to_date"])
    return render(request, "reports/billing_encounters.html", _context(
        request, report, form=form, rows=rows, ran=True, filters=filters,
    ))


@_report_view(service.SECURITY_EVENTS)
def security_events(request):
    report = service.SECURITY_EVENTS
    is_admin = request.user.role_code == Role.SYSTEM_ADMIN
    nav = "security" if is_admin else "reports"
    if request.method != "POST":
        return render(request, "reports/security_events.html", _context(
            request, report, form=SecurityEventsForm(), is_admin=is_admin, nav=nav,
        ))
    form = SecurityEventsForm(request.POST)
    if not form.is_valid():
        return render(request, "reports/security_events.html", _context(
            request, report, form=form, is_admin=is_admin, nav=nav,
        ), status=400)
    filters = form.cleaned_data
    rows = service.security_events(
        request.user, from_date=filters["from_date"], to_date=filters["to_date"],
        event_type=filters["event_type"], client_ip=client_ip(request),
    )
    for row in rows:
        row["EventLabel"] = EVENT_LABELS.get(row["EventType"], row["EventType"])
        row["RoleLabel"] = _ROLE_LABELS.get(row["RoleCode"], row["RoleCode"])
    return render(request, "reports/security_events.html", _context(
        request, report, form=form, rows=rows, ran=True, filters=filters, is_admin=is_admin, nav=nav,
    ))
