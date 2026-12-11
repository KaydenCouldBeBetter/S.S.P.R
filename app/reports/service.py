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
from clinical.amendments import DENIAL_GROUNDS
from patients import service as patient_search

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


FOLLOW_UP_DUE = Report(
    code="RPT-1",
    title="Follow-up due",
    summary="Patients with a chronic problem and no recent visit",
    url_name="reports:follow_up_due",
    roles=(Role.PROVIDER, Role.NURSE),
    procedure="rpt.usp_FollowUpDue",
    parameters=("Months", "DiagnosisCode", "ProviderStaffUserId"),
    result_sets=((
        "PatientId", "FirstName", "LastName", "DateOfBirth", "DiagnosisCode", "Problem",
        "LastVisitAtUtc", "LastProvider",
    ),),
)
BLOOD_PRESSURE = Report(
    code="RPT-2",
    title="Blood pressure above goal",
    summary="Hypertensive patients whose latest reading is above the goal",
    url_name="reports:blood_pressure",
    roles=(Role.PROVIDER, Role.NURSE),
    procedure="rpt.usp_BloodPressureAboveGoal",
    parameters=("GoalSystolic", "GoalDiastolic", "ProviderStaffUserId"),
    result_sets=((
        "PatientId", "FirstName", "LastName", "DateOfBirth", "SystolicMmHg", "DiastolicMmHg",
        "TakenAtUtc", "Provider",
    ),),
)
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
MISSING_CODES = Report(
    code="RPT-4",
    title="Signed visits missing codes",
    summary="Signed visits with no diagnosis code",
    url_name="reports:missing_codes",
    roles=(Role.BILLING, Role.PROVIDER),
    procedure="rpt.usp_EncountersMissingCodes",
    parameters=("FromDate", "ToDate", "ProviderStaffUserId"),
    result_sets=(("EncounterId", "VisitDate", "PatientId", "FirstName", "LastName", "Provider"),),
)
VISIT_VOLUME = Report(
    code="RPT-5",
    title="Visit volume",
    summary="Visits per provider per month, new and established; no patient identifiers",
    url_name="reports:visit_volume",
    roles=(Role.PRACTICE_MANAGER,),
    procedure="rpt.usp_VisitVolume",
    parameters=("FromMonth", "ToMonth", "ProviderStaffUserId"),
    result_sets=((
        "VisitMonth", "ProviderStaffUserId", "Provider", "Visits", "NewPatientVisits", "EstablishedPatientVisits",
    ),),
)
ACCESS_BY_PATIENT = Report(
    code="RPT-6",
    title="Who opened a patient’s record",
    summary="Every view and change of one patient’s record, with emergency access reasons",
    url_name="reports:access_by_patient",
    roles=(Role.PRACTICE_MANAGER,),
    procedure="rpt.usp_AccessByPatient",
    parameters=("PatientId", "FromDate", "ToDate"),
    result_sets=((
        "AuditEventId", "OccurredAtLocal", "Username", "RoleCode", "Action", "ObjectType", "Outcome",
        "BreakGlassReason",
    ),),
)
ACCESS_BY_USER = Report(
    code="RPT-7",
    title="What a staff member accessed",
    summary="Patients one user opened, with after-hours and emergency access counts",
    url_name="reports:access_by_user",
    roles=(Role.PRACTICE_MANAGER,),
    procedure="rpt.usp_AccessByUser",
    parameters=("StaffUserId", "FromDate", "ToDate"),
    result_sets=(
        ("PatientId", "FirstName", "LastName", "DateOfBirth", "Actions", "Views", "Changes", "Denied",
         "BreakGlassUses", "AfterHoursActions", "FirstAtLocal", "LastAtLocal"),
        ("EventType", "Outcome", "Actions", "AfterHoursActions"),
    ),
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
PATIENT_EXPORT = Report(
    code="RPT-9",
    title="Export a patient’s record",
    summary="A patient’s full record, printable, for an access request",
    url_name="reports:patient_export",
    roles=(Role.PROVIDER, Role.PRACTICE_MANAGER),
    procedure="rpt.usp_PatientExport",
    parameters=("PatientId",),
    result_sets=(
        ("PatientId", "MRN", "FirstName", "MiddleName", "LastName", "DateOfBirth", "SexAtBirth", "AddressLine1",
         "AddressLine2", "City", "StateCode", "PostalCode", "Phone", "IsActive", "InactiveReason"),
        ("DiagnosisCode", "Description", "Comment", "OnsetDate", "ResolvedDate", "Status", "ChangeReason"),
        ("MedicationId", "DrugName", "DoseAmount", "DoseUnit", "Route", "Frequency", "StartDate", "EndDate",
         "Status", "OutsidePrescriber"),
        ("MedicationId", "DrugName", "DoseAmount", "DoseUnit", "Frequency", "Status", "ChangeReason",
         "ChangedBy", "ChangedAtUtc"),
        ("Allergen", "AllergenType", "Reaction", "Severity", "OnsetDate", "Status", "ChangeReason"),
        ("EncounterId", "CheckInAtUtc", "Status", "ChiefComplaint", "IntakeNotes", "Provider", "SignedAtUtc",
         "NoteText", "Assessment", "PlanText"),
        ("EncounterId", "AddendumText", "CreatedAtUtc", "CreatedBy"),
        ("EncounterId", "DiagnosisCode", "Description", "Sequence", "Status", "ChangeReason"),
        ("EncounterId", "TakenAtUtc", "SystolicMmHg", "DiastolicMmHg", "PulseBpm", "TempF", "WeightLb",
         "HeightIn", "SpO2Pct", "RespRatePerMin", "PainScore", "Position", "VitalsNote", "Status", "ChangeReason"),
        ("EncounterId", "RequestedOn", "RequestedBy", "TargetDescription", "AmendmentText", "Decision",
         "DenialReason", "RecordedAtUtc"),
    ),
)
EXPORT_SECTIONS = (
    "patient", "problems", "medications", "medication_history", "allergies", "encounters", "addenda",
    "diagnoses", "vitals", "amendments",
)
# Index order: the same order as the requirements' report table.
REPORTS = (
    FOLLOW_UP_DUE, BLOOD_PRESSURE, BILLING_ENCOUNTERS, MISSING_CODES, VISIT_VOLUME,
    ACCESS_BY_PATIENT, ACCESS_BY_USER, SECURITY_EVENTS, PATIENT_EXPORT,
)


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


def _optional_int(value, minimum, maximum):
    if value is not None and (type(value) is not int or not minimum <= value <= maximum):
        raise ReportInvalid(_INVALID)
    return value


def _first_of_month(value):
    _optional_date(value)
    return value if value is None else value.replace(day=1)


@sensitive_variables()
def follow_up_due(actor, *, months=None, diagnosis_code=None, provider_id=None, client_ip=None):
    """RPT-1. Blank months use the practice's follow-up setting."""
    _role_alias(actor, FOLLOW_UP_DUE)
    if diagnosis_code is not None and (
        not isinstance(diagnosis_code, str) or not re.fullmatch(r"[A-Z0-9.]{3,8}", diagnosis_code)
    ):
        raise ReportInvalid(_INVALID)
    rows, = _run(actor, FOLLOW_UP_DUE, (
        _optional_int(months, 1, 60), diagnosis_code, _optional_id(provider_id),
    ), client_ip)
    return rows


@sensitive_variables()
def blood_pressure_above_goal(actor, *, goal_systolic=None, goal_diastolic=None, provider_id=None, client_ip=None):
    """RPT-2. Blank goals use the practice's goal; "above" means strictly greater."""
    _role_alias(actor, BLOOD_PRESSURE)
    rows, = _run(actor, BLOOD_PRESSURE, (
        _optional_int(goal_systolic, 90, 200), _optional_int(goal_diastolic, 50, 130), _optional_id(provider_id),
    ), client_ip)
    return rows


@sensitive_variables()
def missing_codes(actor, *, from_date=None, to_date=None, provider_id=None, client_ip=None):
    """RPT-4. Blank dates mean the last 30 days; the range is at most 1,100 days."""
    _role_alias(actor, MISSING_CODES)
    _date_range(from_date, to_date, 1100)
    rows, = _run(actor, MISSING_CODES, (from_date, to_date, _optional_id(provider_id)), client_ip)
    return rows


@sensitive_variables()
def visit_volume(actor, *, from_month=None, to_month=None, provider_id=None, client_ip=None):
    """RPT-5. Months are sent as their first day. Blank months mean the last 12 months."""
    _role_alias(actor, VISIT_VOLUME)
    from_month, to_month = _first_of_month(from_month), _first_of_month(to_month)
    if from_month is not None and to_month is not None and (
        from_month > to_month
        or (to_month.year - from_month.year) * 12 + to_month.month - from_month.month > 35
    ):
        raise ReportInvalid(_INVALID)
    rows, = _run(actor, VISIT_VOLUME, (from_month, to_month, _optional_id(provider_id)), client_ip)
    return rows


@sensitive_variables()
def access_by_patient(actor, *, patient_id, from_date=None, to_date=None, client_ip=None):
    """RPT-6. The ReportRun row names the patient, so the access review is itself audited."""
    _role_alias(actor, ACCESS_BY_PATIENT)
    if not _valid_id(patient_id):
        raise ReportInvalid(_INVALID)
    _date_range(from_date, to_date, 2200)
    rows, = _run(actor, ACCESS_BY_PATIENT, (patient_id, from_date, to_date), client_ip)
    return rows


@sensitive_variables()
def access_by_user(actor, *, staff_user_id, from_date=None, to_date=None, client_ip=None):
    """RPT-7. Returns the per-patient rows and the totals per action."""
    _role_alias(actor, ACCESS_BY_USER)
    if not _valid_id(staff_user_id):
        raise ReportInvalid(_INVALID)
    _date_range(from_date, to_date, 2200)
    patients, totals = _run(actor, ACCESS_BY_USER, (staff_user_id, from_date, to_date), client_ip)
    return patients, totals


@sensitive_variables()
def patient_export(actor, *, patient_id, client_ip=None):
    """RPT-9. Every section of one patient's record; SQL writes an Export row naming the patient."""
    _role_alias(actor, PATIENT_EXPORT)
    if not _valid_id(patient_id):
        raise ReportInvalid(_INVALID)
    tables = _run(actor, PATIENT_EXPORT, (patient_id,), client_ip)
    record = dict(zip(EXPORT_SECTIONS, tables))
    if len(record["patient"]) != 1 or record["patient"][0]["PatientId"] != patient_id:
        raise ReportUnavailable(_UNAVAILABLE)
    for row in record["amendments"]:
        # Show the denial ground in words, as the chart does, not as its stored code.
        if row.get("DenialReason"):
            row["DenialLabel"] = DENIAL_GROUNDS.get(row["DenialReason"], row["DenialReason"])
    return record


_LOOKUP_SQL = """
EXEC api.usp_Patient_Lookup @ActingUserId = %s, @LastNamePrefix = %s, @DateOfBirth = %s, @ClientIp = %s;
"""
_LOOKUP_COLUMNS = ("PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth")
LOOKUP_ROLES = (Role.PROVIDER, Role.PRACTICE_MANAGER)


@sensitive_variables()
def find_patients(actor, *, last_name_prefix, date_of_birth, client_ip=None):
    """Choose a patient for RPT-6 or RPT-9 by last name and birth date through an audited search.

    The Practice Manager uses the name-and-birth-date lookup, its only patient procedure.
    A Provider uses the existing patient search. Both write a Search ledger row.
    """
    if (
        not isinstance(actor, StaffUser)
        or not actor.is_authenticated
        or not actor.is_active
        or not _valid_id(actor.pk)
    ):
        raise ReportDenied(_DENIED)
    if actor.role_code not in LOOKUP_ROLES:
        raise ReportRoleDenied(_DENIED)
    try:
        if (
            not isinstance(last_name_prefix, str) or len(last_name_prefix.strip()) < 2
            or len(last_name_prefix.encode("utf-16-le")) > 120
        ):
            raise ReportInvalid(_INVALID)
    except UnicodeEncodeError:
        raise ReportInvalid(_INVALID) from None
    if type(date_of_birth) is not date:
        raise ReportInvalid(_INVALID)

    if actor.role_code == Role.PROVIDER:
        try:
            rows = patient_search.search_patients(
                actor, last_name_prefix=last_name_prefix, date_of_birth=date_of_birth,
            )
        except patient_search.PatientSearchDenied:
            failure = ReportDenied(_DENIED)
        except patient_search.PatientSearchInvalid:
            failure = ReportInvalid(_INVALID)
        except patient_search.PatientSearchUnavailable:
            failure = ReportUnavailable(_UNAVAILABLE)
        else:
            return [{column: row[column] for column in _LOOKUP_COLUMNS} for row in rows]
        raise failure

    results = _read_result_sets(
        _ALIASES[actor.role_code], _LOOKUP_SQL, (actor.pk, last_name_prefix, date_of_birth, _client_ip(client_ip)),
    )
    if len(results) != 1 or results[0][0] != _LOOKUP_COLUMNS or any(
        len(row) != len(_LOOKUP_COLUMNS) for row in results[0][1]
    ):
        raise ReportUnavailable(_UNAVAILABLE)
    return [dict(zip(_LOOKUP_COLUMNS, row)) for row in results[0][1]]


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
