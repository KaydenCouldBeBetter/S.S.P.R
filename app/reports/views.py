"""Role-based report pages (US-22 to US-26).

GET shows the filters. Run report is a CSRF-protected POST, so filters stay out of URLs and logs,
and a page load never writes a ReportRun row by itself.
Enke might ask what happens when a Nurse opens the billing URL. The view records an AccessDenied
event with the report code and returns 403 before any report procedure runs.
"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import wraps

from django import forms
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse, HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

from accounts.audit import client_ip
from accounts.models import Role
from clinical.chart import CHART_ROLES
from patients.views import PatientSearchExceptionFilter

from . import selection, service
from .billing_csv import billing_csv_response
from .charts import visit_volume_chart
from .forms import (
    EVENT_LABELS, AccessByUserForm, BillingEncountersForm, BloodPressureForm, DateRangeForm, ExportForm,
    FollowUpForm, MissingCodesForm, PatientLookupForm, SecurityEventsForm, VisitVolumeForm,
)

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
            selection.tidy(request.session)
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


def _age(birth_date, today):
    return today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))


def _list_report(request, report, form_class, template, run, *, initial=None, decorate=None):
    """GET shows the filters; a valid POST runs the audited procedure once and renders its rows."""
    can_open_chart = request.user.role_code in CHART_ROLES
    if request.method != "POST":
        return render(request, template, _context(
            request, report, form=form_class(initial=initial), can_open_chart=can_open_chart,
        ))
    form = form_class(request.POST)
    if not form.is_valid():
        return render(request, template, _context(
            request, report, form=form, can_open_chart=can_open_chart,
        ), status=400)
    rows = run(form.cleaned_data)
    today = datetime.now(timezone.utc).date()
    for row in rows:
        if row.get("DateOfBirth"):
            row["Age"] = _age(row["DateOfBirth"], today)
        if decorate:
            decorate(row)
    return render(request, template, _context(
        request, report, form=form, rows=rows, ran=True, filters=form.cleaned_data, can_open_chart=can_open_chart,
    ))


@_report_view(service.FOLLOW_UP_DUE)
def follow_up_due(request):
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    def months_since(row):
        visit = row["LastVisitAtUtc"]
        row["MonthsSince"] = None if visit is None else round((now - visit).days / 30.44, 1)

    return _list_report(
        request, service.FOLLOW_UP_DUE, FollowUpForm, "reports/follow_up_due.html",
        lambda filters: service.follow_up_due(request.user, **filters, client_ip=client_ip(request)),
        decorate=months_since,
    )


@_report_view(service.BLOOD_PRESSURE)
def blood_pressure(request):
    def above(filters):
        rows = service.blood_pressure_above_goal(request.user, **filters, client_ip=client_ip(request))
        systolic, diastolic = filters["goal_systolic"], filters["goal_diastolic"]
        for row in rows:
            # The amount over goal ("sys +28 · dia +6") for each goal entered on screen (spec 08 §9.5).
            # A blank goal is the practice default, whose value the page doesn't have, so it gets no delta.
            row["OverGoal"] = " · ".join(f"{name} +{value - goal}" for name, value, goal in (
                ("sys", row["SystolicMmHg"], systolic), ("dia", row["DiastolicMmHg"], diastolic),
            ) if goal is not None and value is not None and value > goal)
        return rows

    return _list_report(request, service.BLOOD_PRESSURE, BloodPressureForm, "reports/blood_pressure.html", above)


@_report_view(service.MISSING_CODES)
def missing_codes(request):
    initial = {"provider_id": request.user.pk} if request.user.role_code == Role.PROVIDER else None
    return _list_report(
        request, service.MISSING_CODES, MissingCodesForm, "reports/missing_codes.html",
        lambda filters: service.missing_codes(request.user, **filters, client_ip=client_ip(request)),
        initial=initial,
    )


@_report_view(service.VISIT_VOLUME)
def visit_volume(request):
    report = service.VISIT_VOLUME
    if request.method != "POST":
        return render(request, "reports/visit_volume.html", _context(request, report, form=VisitVolumeForm()))
    form = VisitVolumeForm(request.POST)
    if not form.is_valid():
        return render(request, "reports/visit_volume.html", _context(request, report, form=form), status=400)
    rows = service.visit_volume(request.user, **form.cleaned_data, client_ip=client_ip(request))
    providers = sorted({(row["Provider"], row["ProviderStaffUserId"]) for row in rows})
    months = defaultdict(lambda: {"by_provider": {}, "new": 0, "established": 0, "total": 0})
    for row in rows:
        month = months[row["VisitMonth"]]
        month["by_provider"][row["ProviderStaffUserId"]] = row["Visits"]
        month["new"] += row["NewPatientVisits"]
        month["established"] += row["EstablishedPatientVisits"]
        month["total"] += row["Visits"]
    table = [
        {"month": month, "cells": [values["by_provider"].get(pk, 0) for _, pk in providers], **values}
        for month, values in sorted(months.items())
    ]
    total = sum(month["total"] for month in table)
    busiest = max(table, key=lambda month: month["total"], default=None)
    return render(request, "reports/visit_volume.html", _context(
        request, report, form=form, ran=True, rows=rows, table=table, providers=[name for name, _ in providers],
        total=total, busiest=busiest, last_month=table[-1]["month"] if table else None,
        new_share=round(100 * sum(month["new"] for month in table) / total) if total else 0,
        chart=visit_volume_chart(table),
    ))


def _patient_picker(request, report):
    """Find a patient by last name and birth date, then keep the choice behind an opaque handle.

    GET and HEAD only show the search form. Choosing and Change patient are CSRF-protected POSTs.
    """
    action = request.POST.get("action") if request.method == "POST" else None
    if action == "choose":
        offered = selection.read_offer(request, report.code, request.POST.get("offer"))
        if offered is None:
            return _response("Choose a patient from the latest search results.", 400)
        handle = selection.select(request.session, report.code, *offered)
        return redirect(f"{report.url_name}_selected", handle=handle)
    if action == "change":
        selection.forget(request.session, report.code, request.POST.get("handle"))
        return redirect(report.url_name)
    if action not in (None, "find"):
        return _response("Choose a report action.", 400)
    form = PatientLookupForm(request.POST if action == "find" else None)
    results, status = None, 200
    if action == "find":
        if form.is_valid():
            results = service.find_patients(request.user, **form.cleaned_data, client_ip=client_ip(request))
            selection.offer_tokens(request, report.code, results)
        else:
            status = 400
    return render(request, "reports/patient_picker.html", _context(
        request, report, form=form, results=results,
    ), status=status)


def _selected(request, report, handle):
    chosen = selection.selected_patient(request.session, report.code, handle)
    if chosen is None:
        raise service.ReportNotFound
    return chosen


@_report_view(service.ACCESS_BY_PATIENT)
def access_by_patient(request):
    return _patient_picker(request, service.ACCESS_BY_PATIENT)


@_report_view(service.ACCESS_BY_PATIENT)
def access_by_patient_selected(request, handle):
    report = service.ACCESS_BY_PATIENT
    patient_id, label = _selected(request, report, handle)
    context = _context(request, report, patient_label=label, handle=handle)
    if request.method != "POST":
        return render(request, "reports/access_by_patient.html", {**context, "form": DateRangeForm()})
    form = DateRangeForm(request.POST)
    if not form.is_valid():
        return render(request, "reports/access_by_patient.html", {**context, "form": form}, status=400)
    rows = service.access_by_patient(request.user, patient_id=patient_id, **form.cleaned_data,
                                     client_ip=client_ip(request))
    for row in rows:
        row["RoleLabel"] = _ROLE_LABELS.get(row["RoleCode"], row["RoleCode"])
    return render(request, "reports/access_by_patient.html", {
        **context, "form": form, "rows": rows, "ran": True, "filters": form.cleaned_data,
    })


@_report_view(service.ACCESS_BY_USER)
def access_by_user(request):
    report = service.ACCESS_BY_USER
    if request.method != "POST":
        return render(request, "reports/access_by_user.html", _context(request, report, form=AccessByUserForm()))
    form = AccessByUserForm(request.POST)
    if not form.is_valid():
        return render(request, "reports/access_by_user.html", _context(request, report, form=form), status=400)
    patients, totals = service.access_by_user(request.user, **form.cleaned_data, client_ip=client_ip(request))
    # A patient name in these rows can open RPT-6 for that patient without a second lookup.
    selection.offer_tokens(request, service.ACCESS_BY_PATIENT.code, patients)
    summary = {
        "views": sum(row["Actions"] for row in totals if row["EventType"] == "View"),
        "changes": sum(row["Actions"] for row in totals if row["EventType"] in ("Create", "Update")),
        "emergency": sum(row["Actions"] for row in totals if row["EventType"] == "BreakGlass"),
        "denied": sum(row["Actions"] for row in totals if row["Outcome"] == "Denied"),
        "after_hours": sum(row["AfterHoursActions"] for row in totals),
    }
    staff_name = dict(form.fields["staff_user_id"].choices).get(form.cleaned_data["staff_user_id"], "")
    return render(request, "reports/access_by_user.html", _context(
        request, report, form=form, rows=patients, totals=totals, summary=summary, ran=True,
        filters=form.cleaned_data, staff_name=staff_name, linked=selection.MAX_LIVE_OFFERS,
        unlinked=sum(row["offer"] is None for row in patients),
    ))


@_report_view(service.PATIENT_EXPORT)
def patient_export(request):
    return _patient_picker(request, service.PATIENT_EXPORT)


@_report_view(service.PATIENT_EXPORT)
def patient_export_selected(request, handle):
    report = service.PATIENT_EXPORT
    patient_id, label = _selected(request, report, handle)
    form = ExportForm(request.POST if request.method == "POST" else None)
    context = _context(request, report, patient_label=label, handle=handle, form=form)
    if request.method != "POST":
        return render(request, "reports/patient_export.html", context)
    if request.POST.get("action") != "create" or not form.is_valid():
        return render(request, "reports/patient_export.html", context, status=400)
    # Work out everything shown with the record before SQL writes the Export row.
    received = form.cleaned_data["request_received"]
    respond_by = received + timedelta(days=30) if received else None
    record = service.patient_export(request.user, patient_id=patient_id, client_ip=client_ip(request))
    return render(request, "reports/patient_record.html", {
        "report": report,
        "record": record,
        "patient": record["patient"][0],
        "encounters": _encounters(record),
        "medications": _medications(record),
        "received": received,
        "respond_by": respond_by,
        "exported_at": datetime.now(timezone.utc),
    })


def _medications(record):
    history = defaultdict(list)
    for row in record["medication_history"]:
        history[row["MedicationId"]].append(row)
    return [{**row, "history": history.get(row["MedicationId"], [])} for row in record["medications"]]


def _encounters(record):
    grouped = {key: defaultdict(list) for key in ("addenda", "diagnoses", "vitals")}
    for key, rows in grouped.items():
        for row in record[key]:
            rows[row["EncounterId"]].append(row)
    return [
        {**row, **{key: rows.get(row["EncounterId"], []) for key, rows in grouped.items()}}
        for row in record["encounters"]
    ]
