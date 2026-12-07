"""US-07 patient search through the role-scoped, audited SQL Server procedure."""

import re
from datetime import date

from django.core.exceptions import ImproperlyConfigured
from django.db import Error, connections
from django.utils.connection import ConnectionDoesNotExist
from django.views.decorators.debug import sensitive_variables

from accounts.models import Role, StaffUser

_SEARCH_ALIASES = {
    Role.PROVIDER: "rt_provider",
    Role.NURSE: "rt_nurse",
    Role.MEDICAL_ASSISTANT: "rt_ma",
    Role.FRONT_DESK: "rt_frontdesk",
    Role.BILLING: "rt_billing",
}
_SEARCH_SQL = """
EXEC api.usp_Patient_Search
    @ActingUserId = %s, @LastNamePrefix = %s, @DateOfBirth = %s, @Phone = %s;
"""
_SEARCH_COLUMNS = ("PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth", "Phone")
_DENIED = "You do not have access to patient search."
_INVALID = "Enter a valid last name prefix, date of birth, or ten-digit phone number."
_UNAVAILABLE = "Patient search is temporarily unavailable."

# pyodbc puts the native SQL Server error number at the end of its diagnostic record.
_ODBC_ERROR_NUMBER = re.compile(r"\((-?\d+)\)(?= \(SQL\w+\)|; \[|$)")


class PatientSearchDenied(Exception):
    """The actor cannot use patient search."""


class PatientSearchRoleDenied(PatientSearchDenied):
    """The authenticated actor is refused before a SQL search can run."""


class PatientSearchInvalid(Exception):
    """The search criteria were rejected."""


class PatientSearchUnavailable(Exception):
    """The audited search could not return a complete result."""


def audit_web_role_denial(actor):
    """Record a web-layer refusal without including patient or request data."""
    try:
        connection = connections["default"]
        if connection.in_atomic_block or not connection.get_autocommit():
            raise PatientSearchUnavailable(_UNAVAILABLE)
        with connection.cursor() as cursor:
            cursor.execute(
                "EXEC audit.usp_LogSecurityEvent @EventType=%s, @Outcome=%s, "
                "@StaffUserId=%s, @ObjectType=%s;",
                ("AccessDenied", "Denied", actor.pk, "Patient_Search"),
            )
    except (Error, ConnectionDoesNotExist, ImproperlyConfigured):
        raise PatientSearchUnavailable(_UNAVAILABLE) from None


def _search_error(error):
    driver_error = error.__cause__ or error
    # mssql-python exposes the native number on the underlying exception.
    number = getattr(driver_error, "native_error", None)
    if number is None and driver_error.args and isinstance(driver_error.args[-1], str):
        match = _ODBC_ERROR_NUMBER.search(driver_error.args[-1])
        if match:
            number = int(match[1])

    if number in (229, 50001):
        return PatientSearchDenied(_DENIED)
    if number == 50006:
        return PatientSearchInvalid(_INVALID)
    return PatientSearchUnavailable(_UNAVAILABLE)


@sensitive_variables()
def search_patients(actor, *, last_name_prefix=None, date_of_birth=None, phone=None):
    """Search as a signed-in StaffUser using a name prefix, date, or ten-digit phone."""
    if (
        not isinstance(actor, StaffUser)
        or not actor.is_authenticated
        or not actor.is_active
        or actor.pk is None
    ):
        raise PatientSearchDenied(_DENIED)
    alias = _SEARCH_ALIASES.get(actor.role_code)
    if alias is None:
        raise PatientSearchRoleDenied(_DENIED)

    # Reject values SQL Server could silently truncate to the procedure parameter widths.
    try:
        if last_name_prefix is not None and (
            not isinstance(last_name_prefix, str) or len(last_name_prefix.encode("utf-16-le")) > 120
        ):
            raise PatientSearchInvalid(_INVALID)
    except UnicodeEncodeError:
        raise PatientSearchInvalid(_INVALID) from None
    if date_of_birth is not None and type(date_of_birth) is not date:
        raise PatientSearchInvalid(_INVALID)
    if phone not in (None, "") and (not isinstance(phone, str) or not re.fullmatch(r"[0-9]{10}", phone)):
        raise PatientSearchInvalid(_INVALID)

    rows = None
    result_set_count = 0
    try:
        connection = connections[alias]
        # The procedure owns the transaction and commits its audit before returning rows.
        if connection.in_atomic_block or not connection.get_autocommit():
            raise PatientSearchUnavailable(_UNAVAILABLE)

        with connection.cursor() as cursor:
            cursor.execute(_SEARCH_SQL, (actor.pk, last_name_prefix, date_of_birth, phone))
            while True:
                if cursor.description:
                    result_set_count += 1
                    columns = tuple(column[0] for column in cursor.description)
                    result = cursor.fetchall()
                    if columns == _SEARCH_COLUMNS:
                        rows = result
                if not cursor.nextset():
                    break
    except (ConnectionDoesNotExist, ImproperlyConfigured):
        failure = PatientSearchUnavailable(_UNAVAILABLE)
    except Error as error:
        failure = _search_error(error)
    else:
        if result_set_count == 1 and rows is not None:
            return [dict(zip(_SEARCH_COLUMNS, row)) for row in rows]
        failure = PatientSearchUnavailable(_UNAVAILABLE)

    # Keep raw driver diagnostics out of the exception chain.
    raise failure
