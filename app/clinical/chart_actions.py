"""Shared database and HTTP boundaries for chart actions."""

from django.contrib.auth.views import redirect_to_login
from django.db import Error
from django.urls import reverse
from django.views.decorators.debug import sensitive_variables

from . import chart_views, patient_workspace
from .vitals import (
    VitalsConflict, VitalsDenied, VitalsInvalid, VitalsNotFound, VitalsUnavailable,
    _call, _read_result_sets, _valid_id,
)


@sensitive_variables()
def read_sections(alias, sql, params, *contracts):
    result_sets = _read_result_sets(alias, sql, params)
    if len(result_sets) != len(contracts):
        raise VitalsUnavailable
    sections = []
    for (columns, rows), expected in zip(result_sets, contracts):
        if columns != expected or any(len(row) != len(columns) for row in rows):
            raise VitalsUnavailable
        sections.append([dict(zip(columns, row)) for row in rows])
    return sections


@sensitive_variables()
def saved_id(alias, sql, params, column):
    rows = _call(alias, sql, params, expected_columns=(column,))
    if len(rows) != 1 or len(rows[0]) != 1 or not _valid_id(rows[0][0]):
        raise VitalsUnavailable
    return rows[0][0]


def refuse(actor, object_type, *, status=403, message="You do not have access to this action."):
    try:
        _call("default", """
EXEC audit.usp_LogSecurityEvent @EventType = 'AccessDenied', @Outcome = 'Denied',
    @StaffUserId = %s, @ObjectType = %s;
""", (actor.pk, object_type))
    except (VitalsUnavailable, VitalsDenied):
        return failure(VitalsUnavailable())
    return chart_views._response(message, status)


def selected(request, handle, roles, object_type):
    actor = request.user
    if not actor.is_authenticated:
        return None, redirect_to_login(reverse("patients:search"), reverse("account_login"))
    if not actor.is_active:
        return None, failure(VitalsDenied())
    if actor.role_code not in roles:
        return None, refuse(actor, object_type)
    patient_id = patient_workspace.selected_patient(request.session, handle)
    if patient_id is None:
        return None, refuse(actor, object_type, status=404, message="The selected chart was not found.")
    return patient_id, None


def failure(error):
    if isinstance(error, VitalsDenied):
        return chart_views._response("You do not have access to this action.", 403)
    if isinstance(error, VitalsNotFound):
        return chart_views._response("The selected record was not found.", 404)
    if isinstance(error, VitalsInvalid):
        return chart_views._response("Check the submitted fields and try again.", 400)
    if isinstance(error, VitalsConflict):
        return chart_views._response("The record changed or this action is no longer available. Reload and try again.", 409)
    return chart_views._response("The chart action is temporarily unavailable.", 503)


FAILURES = (VitalsDenied, VitalsNotFound, VitalsInvalid, VitalsConflict, VitalsUnavailable, Error)
