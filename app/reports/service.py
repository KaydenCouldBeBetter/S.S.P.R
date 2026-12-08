"""RPT-1 to RPT-9 through the role-scoped, audited rpt procedures (US-22 to US-26).

Each procedure checks the caller, writes its ReportRun or Export row, commits, then returns rows.
This module picks the runtime connection from the signed-in role, validates filters before SQL,
binds every value as a driver parameter, and drains and checks every result set.
"""

import re
from dataclasses import dataclass
from datetime import date

from django.core.exceptions import ImproperlyConfigured
from django.db import Error, connections
from django.utils.connection import ConnectionDoesNotExist
from django.views.decorators.debug import sensitive_variables

from accounts.models import Role, StaffUser

_ALIASES = {
    Role.PROVIDER: "rt_provider",
    Role.NURSE: "rt_nurse",
    Role.BILLING: "rt_billing",
    Role.PRACTICE_MANAGER: "rt_manager",
    Role.SYSTEM_ADMIN: "rt_sysadmin",
}
_DENIED = "You do not have access to this report."
_INVALID = "Check the report filters and try again."
_UNAVAILABLE = "Reports are temporarily unavailable."
# pyodbc puts the native SQL Server error number at the end of its diagnostic record.
_ODBC_ERROR_NUMBER = re.compile(r"\((-?\d+)\)(?= \(SQL\w+\)|; \[|$)")
_MAX_ID = 2_147_483_647

SECURITY_EVENT_TYPES = (
    "SignInFailed", "Lockout", "MfaEnrolled", "AccountCreated", "AccountDisabled",
    "AccountChanged", "PasswordReset", "BreakGlass", "AccessDenied",
)


class ReportDenied(Exception):
    """The actor cannot run this report."""


class ReportRoleDenied(ReportDenied):
    """An active staff member was refused by the service before SQL."""


class ReportInvalid(Exception):
    """The filters do not fit the procedure contract."""


class ReportNotFound(Exception):
    """The selected patient or staff member does not exist."""


class ReportUnavailable(Exception):
    """The audited report could not return a complete result."""


@dataclass(frozen=True)
class Report:
    code: str
    title: str
    summary: str
    url_name: str
    roles: tuple
    procedure: str
    parameters: tuple
    result_sets: tuple


BILLING_ENCOUNTERS = Report(
    code="RPT-3",
    title="Encounters for billing",
    summary="Visits with insurance on the visit date, diagnosis codes and signed status",
    url_name="reports:billing_encounters",
    roles=(Role.BILLING,),
    procedure="rpt.usp_BillingEncounters",
    parameters=("FromDate", "ToDate", "ProviderStaffUserId", "ForExport"),
    result_sets=((
        "EncounterId", "VisitDate", "PatientId", "FirstName", "LastName", "DateOfBirth",
        "PrimaryPayer", "PrimaryMemberId", "PrimaryGroup", "SecondaryPayer", "SecondaryMemberId",
        "Provider", "DiagnosisCodes", "IsSigned",
    ),),
)
SECURITY_EVENTS = Report(
    code="RPT-8",
    title="Security events",
    summary="Failed sign-ins, lockouts, account changes, access denials and emergency access",
    url_name="reports:security_events",
    roles=(Role.PRACTICE_MANAGER, Role.SYSTEM_ADMIN),
    procedure="rpt.usp_SecurityEvents",
    parameters=("FromDate", "ToDate", "EventType"),
    result_sets=((
        "AuditEventId", "OccurredAtLocal", "EventType", "Outcome", "Username", "RoleCode",
        "ClientIp", "ObjectType", "ObjectId", "PatientId", "PatientName", "BreakGlassReason",
    ),),
)
# Index order: the same order as the requirements' report table.
REPORTS = (BILLING_ENCOUNTERS, SECURITY_EVENTS)


def reports_for(actor):
    """The reports the actor's role may run, in index order."""
    role = getattr(actor, "role_code", None)
    return [report for report in REPORTS if role in report.roles]


def _valid_id(value):
    return type(value) is int and 0 < value <= _MAX_ID


@sensitive_variables()
def _role_alias(actor, report):
    if (
        not isinstance(actor, StaffUser)
        or not actor.is_authenticated
        or not actor.is_active
        or not _valid_id(actor.pk)
    ):
        raise ReportDenied(_DENIED)
    if actor.role_code not in report.roles:
        raise ReportRoleDenied(_DENIED)
    return _ALIASES[actor.role_code]


_EARLIEST = date(2000, 1, 1)
_LATEST = date(2099, 12, 31)


def _optional_date(value):
    # SQL adds a day or a month to these dates, so stay well inside the date type's range.
    if value is not None and (type(value) is not date or not _EARLIEST <= value <= _LATEST):
        raise ReportInvalid(_INVALID)
    return value


def _date_range(from_date, to_date, max_days):
    _optional_date(from_date)
    _optional_date(to_date)
    if from_date is not None and to_date is not None and (
        from_date > to_date or (to_date - from_date).days > max_days
    ):
        raise ReportInvalid(_INVALID)


def _optional_id(value):
    if value is not None and not _valid_id(value):
        raise ReportInvalid(_INVALID)
    return value


def _client_ip(value):
    if value is not None and (not isinstance(value, str) or len(value) > 45):
        return None
    return value


@sensitive_variables()
def _database_failure(error):
    driver_error = error.__cause__ or error
    number = getattr(driver_error, "native_error", None)
    if number is None and driver_error.args and isinstance(driver_error.args[-1], str):
        match = _ODBC_ERROR_NUMBER.search(driver_error.args[-1])
        if match:
            number = int(match[1])

    if number in (229, 50001):
        return ReportDenied(_DENIED)
    if number == 50006:
        return ReportInvalid(_INVALID)
    if number == 50003:
        return ReportNotFound("The selected record could not be found.")
    return ReportUnavailable(_UNAVAILABLE)


@sensitive_variables()
def _read_result_sets(alias, sql, params):
    result_sets = []
    try:
        connection = connections[alias]
        # The procedure owns the transaction and commits its audit row before returning rows.
        if connection.in_atomic_block or not connection.get_autocommit():
            raise ReportUnavailable(_UNAVAILABLE)
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            while True:
                if cursor.description:
                    columns = tuple(column[0] for column in cursor.description)
                    result_sets.append((columns, cursor.fetchall()))
                if not cursor.nextset():
                    break
    except (ConnectionDoesNotExist, ImproperlyConfigured):
        failure = ReportUnavailable(_UNAVAILABLE)
    except Error as error:
        failure = _database_failure(error)
    else:
        return result_sets

    # Raise outside the driver exception handler so diagnostics stay out of the chain.
    raise failure


@sensitive_variables()
def _run(actor, report, values, client_ip):
    """Call the report's procedure with named, bound arguments and check every result set."""
    alias = _role_alias(actor, report)
    assignments = ", ".join(f"@{name} = %s" for name in ("ActingUserId", *report.parameters, "ClientIp"))
    sql = f"EXEC {report.procedure} {assignments};"
    params = (actor.pk, *values, _client_ip(client_ip))
    results = _read_result_sets(alias, sql, params)
    if len(results) != len(report.result_sets):
        raise ReportUnavailable(_UNAVAILABLE)
    tables = []
    for expected, (columns, rows) in zip(report.result_sets, results):
        if columns != expected or any(len(row) != len(columns) for row in rows):
            raise ReportUnavailable(_UNAVAILABLE)
        tables.append([dict(zip(columns, row)) for row in rows])
    return tables


@sensitive_variables()
def billing_encounters(actor, *, from_date=None, to_date=None, provider_id=None, for_export=False,
                       client_ip=None):
    """RPT-3. Blank dates mean today at the practice; the range is at most 92 days.

    for_export=True is the CSV download: SQL audits the same call as Export instead of ReportRun.
    """
    _role_alias(actor, BILLING_ENCOUNTERS)
    _date_range(from_date, to_date, 92)
    if type(for_export) is not bool:
        raise ReportInvalid(_INVALID)
    rows, = _run(actor, BILLING_ENCOUNTERS, (from_date, to_date, _optional_id(provider_id), for_export), client_ip)
    return rows


@sensitive_variables()
def security_events(actor, *, from_date=None, to_date=None, event_type=None, client_ip=None):
    """RPT-8. Blank dates mean the last 30 days. The System Admin receives no patient details."""
    _role_alias(actor, SECURITY_EVENTS)
    _date_range(from_date, to_date, 2200)
    if event_type is not None and event_type not in SECURITY_EVENT_TYPES:
        raise ReportInvalid(_INVALID)
    rows, = _run(actor, SECURITY_EVENTS, (from_date, to_date, event_type), client_ip)
    if actor.role_code == Role.SYSTEM_ADMIN and any(
        row["PatientId"] is not None or row["PatientName"] is not None or row["BreakGlassReason"] is not None
        for row in rows
    ):
        # Defense in depth: never render patient details the procedure should have withheld.
        raise ReportUnavailable(_UNAVAILABLE)
    return rows


def audit_report_denial(actor, report_code, client_ip=None):
    """Record a web-layer role refusal with the report code only: no filters or patient data."""
    try:
        connection = connections["default"]
        if connection.in_atomic_block or not connection.get_autocommit():
            raise ReportUnavailable(_UNAVAILABLE)
        with connection.cursor() as cursor:
            cursor.execute(
                "EXEC audit.usp_LogSecurityEvent @EventType = %s, @Outcome = %s, "
                "@StaffUserId = %s, @ObjectType = %s, @ClientIp = %s;",
                ("AccessDenied", "Denied", actor.pk, report_code, _client_ip(client_ip)),
            )
    except (Error, ConnectionDoesNotExist, ImproperlyConfigured):
        raise ReportUnavailable(_UNAVAILABLE) from None
