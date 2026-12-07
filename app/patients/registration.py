"""US-08 registration boundary for the Front Desk runtime connection.

The procedure owns duplicate detection and commits its audit before it returns.
It stores the supplied override reason directly in ledger Detail. A future
override caller must verify that this actor acknowledged the warning for these
inputs and supply an approved, server-controlled reason free of patient data.
The procedure rechecks for duplicates but accepts no acknowledged match IDs.

Enke might ask whether a reason can carry patient identifiers. The app sends
only the approved enum label and rejects submitted free text before calling SQL.
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import Enum

from django.core.exceptions import ImproperlyConfigured
from django.db import Error, connections
from django.utils.connection import ConnectionDoesNotExist
from django.views.decorators.debug import sensitive_variables

from accounts.models import Role, StaffUser

_REGISTER_SQL = """
SET NOCOUNT ON;
DECLARE @patient_id int;
EXEC api.usp_Patient_Register
    @ActingUserId = %s, @FirstName = %s, @LastName = %s, @DateOfBirth = %s,
    @SexAtBirth = %s, @AddressLine1 = %s, @City = %s, @StateCode = %s,
    @PostalCode = %s, @Phone = %s, @MiddleName = %s, @AddressLine2 = %s,
    @OverrideReason = %s, @NewPatientId = @patient_id OUTPUT;
SELECT @patient_id AS NewPatientId;
"""
_AUDIT_DENIAL_SQL = """
EXEC audit.usp_LogSecurityEvent
    @EventType = %s, @Outcome = %s, @StaffUserId = %s, @ObjectType = %s;
"""
_MATCH_COLUMNS = ("PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth", "Phone")
_OUTPUT_COLUMNS = ("NewPatientId",)
_ODBC_ERROR_NUMBER = re.compile(r"\((-?\d+)\)(?= \(SQL\w+\)|; \[|$)")
_DENIED = "You do not have access to patient registration."
_INVALID = "Check the registration fields."
_UNAVAILABLE = "Patient registration is temporarily unavailable."


class RegistrationOverrideReason(Enum):
    """Server-controlled reasons that can be written to the audit ledger."""

    SHARED_HOUSEHOLD_PHONE = "Shared household phone"
    VERIFIED_DISTINCT_PATIENT = "Verified distinct patient"


class PatientRegistrationDenied(Exception):
    """Registration access was refused."""


class PatientRegistrationRoleDenied(PatientRegistrationDenied):
    """Django refused the role before SQL Server could audit the attempt."""


class PatientRegistrationInvalid(Exception):
    """Registration details were rejected."""


class PatientRegistrationUnavailable(Exception):
    """Registration could not confirm a complete result."""


@dataclass(frozen=True, slots=True)
class RegisteredPatient:
    patient_id: int


@dataclass(frozen=True, slots=True, repr=False)
class DuplicatePatientMatch:
    patient_id: int
    first_name: str
    middle_name: str | None
    last_name: str
    date_of_birth: date
    phone: str


@dataclass(frozen=True, slots=True, repr=False)
class RegistrationMatches:
    matches: tuple[DuplicatePatientMatch, ...]


def _is_active_staff(actor):
    return (
        isinstance(actor, StaffUser)
        and actor.is_authenticated
        and actor.is_active
        and actor.pk is not None
    )


@sensitive_variables()
def _registration_text(value, width, *, optional=False):
    if optional and value is None:
        return None
    if not isinstance(value, str) or "\0" in value:
        raise PatientRegistrationInvalid(_INVALID)

    # SQL Server counts UTF-16 code units for nvarchar parameters.
    try:
        fits = len(value.encode("utf-16-le")) <= 2 * width
    except UnicodeEncodeError:
        fits = False
    if not fits:
        raise PatientRegistrationInvalid(_INVALID)
    if not value.strip():
        if optional:
            return None
        raise PatientRegistrationInvalid(_INVALID)
    return value


@sensitive_variables()
def _run_procedure(alias, statement, parameters):
    connection = connections[alias]
    # Changing autocommit here could commit a caller's unrelated work.
    if connection.in_atomic_block or not connection.get_autocommit():
        raise PatientRegistrationUnavailable(_UNAVAILABLE)

    sets = []
    with connection.cursor() as cursor:
        cursor.execute(statement, parameters)
        while True:
            if cursor.description:
                columns = tuple(column[0] for column in cursor.description)
                sets.append((columns, cursor.fetchall()))
            if not cursor.nextset():
                return sets


@sensitive_variables()
def _registration_error(error):
    driver_error = error.__cause__ or error
    number = getattr(driver_error, "native_error", None)
    if number is None and driver_error.args and isinstance(driver_error.args[-1], str):
        match = _ODBC_ERROR_NUMBER.search(driver_error.args[-1])
        if match:
            number = int(match[1])

    if number in (229, 50001):
        return PatientRegistrationDenied(_DENIED)
    if number == 50006:
        return PatientRegistrationInvalid(_INVALID)
    return PatientRegistrationUnavailable(_UNAVAILABLE)


def audit_registration_role_denial(actor):
    """Record a local role refusal through the web account's audit procedure."""
    if not _is_active_staff(actor) or actor.role_code == Role.FRONT_DESK:
        raise PatientRegistrationDenied(_DENIED)

    try:
        sets = _run_procedure(
            "default", _AUDIT_DENIAL_SQL, ("AccessDenied", "Denied", actor.pk, "Patient_Register")
        )
    except (Error, ConnectionDoesNotExist, ImproperlyConfigured):
        pass
    else:
        if not sets:
            return
    raise PatientRegistrationUnavailable(_UNAVAILABLE)


@sensitive_variables()
def require_registration_actor(actor):
    """Require an authenticated active Front Desk staff member."""
    if not _is_active_staff(actor):
        raise PatientRegistrationDenied(_DENIED)
    if actor.role_code != Role.FRONT_DESK:
        raise PatientRegistrationRoleDenied(_DENIED)
    return actor.pk


@sensitive_variables()
def register_patient(
    actor, *, first_name, last_name, date_of_birth, sex_at_birth, address_line1,
    city, state_code, postal_code, phone, middle_name=None, address_line2=None,
    override_reason: RegistrationOverrideReason | None = None,
) -> RegisteredPatient | RegistrationMatches:
    """Submit registration with duplicate protection and return the audited outcome.

    On the first submission, leave override_reason unset. A caller may supply
    an approved reason only after verifying this actor acknowledged a warning
    for these same inputs. The caller must prevent duplicate confirmation
    submissions.

    Local role refusals must be audited by the caller. SQL actor refusals
    (50001) already leave an AccessDenied row through app.usp_RequireActor.
    An unavailable result can occur after SQL commits, so callers must not
    automatically retry a write that returned an incomplete result.
    """
    staff_id = require_registration_actor(actor)

    if (
        type(date_of_birth) is not date
        or not date(1900, 1, 1) <= date_of_birth <= datetime.now(UTC).date()
        or not isinstance(sex_at_birth, str)
        or sex_at_birth not in ("F", "M", "X", "U")
        or not isinstance(state_code, str)
        or not re.fullmatch(r"[A-Z]{2}", state_code)
        or not isinstance(postal_code, str)
        or not re.fullmatch(r"[0-9]{5}(?:-[0-9]{4})?", postal_code)
        or not isinstance(phone, str)
        or not re.fullmatch(r"[0-9]{10}", phone)
        or (override_reason is not None and not isinstance(override_reason, RegistrationOverrideReason))
    ):
        raise PatientRegistrationInvalid(_INVALID)

    parameters = (
        staff_id,
        _registration_text(first_name, 50),
        _registration_text(last_name, 60),
        date_of_birth,
        sex_at_birth,
        _registration_text(address_line1, 100),
        _registration_text(city, 60),
        state_code,
        postal_code,
        phone,
        _registration_text(middle_name, 50, optional=True),
        _registration_text(address_line2, 100, optional=True),
        override_reason.value if override_reason is not None else None,
    )

    try:
        sets = _run_procedure("rt_frontdesk", _REGISTER_SQL, parameters)
    except (ConnectionDoesNotExist, ImproperlyConfigured):
        failure = PatientRegistrationUnavailable(_UNAVAILABLE)
    except Error as error:
        failure = _registration_error(error)
    else:
        if len(sets) == 2:
            (match_columns, matches), (output_columns, output) = sets
            if (
                match_columns == _MATCH_COLUMNS
                and output_columns == _OUTPUT_COLUMNS
                and len(output) == 1
                and len(output[0]) == 1
            ):
                patient_id = output[0][0]
                if not matches and type(patient_id) is int and patient_id > 0:
                    return RegisteredPatient(patient_id)
                if patient_id is None and matches and all(
                    len(row) == len(_MATCH_COLUMNS) for row in matches
                ):
                    return RegistrationMatches(tuple(DuplicatePatientMatch(*row) for row in matches))
        failure = PatientRegistrationUnavailable(_UNAVAILABLE)

    # Raise outside the driver exception handler to keep diagnostics out of the exception chain.
    raise failure
