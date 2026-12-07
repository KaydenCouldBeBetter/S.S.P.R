"""Audited contact, insurance and check-in procedures for US-09 and US-10."""

import re
from datetime import date
from enum import StrEnum

from django.core.exceptions import ImproperlyConfigured
from django.db import Error, connections
from django.utils.connection import ConnectionDoesNotExist
from django.views.decorators.debug import sensitive_variables

from accounts.models import Role, StaffUser

from .service import _ODBC_ERROR_NUMBER

_DENIED = "You do not have access to this Front Desk operation."
_UNAVAILABLE = "The Front Desk operation is temporarily unavailable."
_NOT_FOUND = "The requested record could not be found."
_INVALID_CONTACT = "Check the required contact fields and their formats."
_INVALID_INSURANCE = "Check the payer, member information, and coverage details."
_INVALID_PROVIDER = "Choose an active provider."
_CHECK_IN_CONFLICT = "This patient is inactive or already has an open encounter today."
_INSURANCE_CONFLICT = "There is already an active plan with that coverage rank."

_WEB_DENIAL_SQL = """
EXEC audit.usp_LogSecurityEvent @EventType = %s, @Outcome = %s, @StaffUserId = %s, @ObjectType = %s;
"""
_PATIENT_SQL = "EXEC api.usp_Patient_Get @ActingUserId = %s, @PatientId = %s;"
_PATIENT_COLUMNS = (
    "PatientId", "MRN", "FirstName", "MiddleName", "LastName", "DateOfBirth",
    "SexAtBirth", "AddressLine1", "AddressLine2", "City", "StateCode",
    "PostalCode", "Phone", "IsActive", "InactiveReason", "RowVer",
)
_CONTACT_COLUMNS = (
    "PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth",
    "AddressLine1", "AddressLine2", "City", "StateCode", "PostalCode",
    "Phone", "IsActive", "RowVer",
)
_UPDATE_CONTACT_SQL = """
EXEC api.usp_Patient_UpdateContact
    @ActingUserId = %s, @PatientId = %s, @RowVer = %s, @FirstName = %s,
    @LastName = %s, @AddressLine1 = %s, @City = %s, @StateCode = %s,
    @PostalCode = %s, @Phone = %s, @MiddleName = %s, @AddressLine2 = %s,
    @ChangeReason = %s;
"""
_PAYERS_SQL = "EXEC api.usp_Payer_List @ActingUserId = %s;"
_PAYER_COLUMNS = ("PayerId", "PayerName", "PayerType")
_INSURANCE_SQL = "EXEC api.usp_Insurance_List @ActingUserId = %s, @PatientId = %s;"
_INSURANCE_COLUMNS = (
    "InsuranceId", "PayerId", "PayerName", "MemberId", "GroupNumber",
    "SubscriberRelationship", "CoverageRank", "EffectiveDate", "EndDate", "IsActive",
)
# Use the database's code page to reject a lossy or oversized varchar conversion
# before the procedure can narrow either bound value to varchar(30).
_SAVE_INSURANCE_SQL = """
SET NOCOUNT ON;
DECLARE @member nvarchar(max) = %s, @group nvarchar(max) = %s, @saved int;
DECLARE @member_varchar varchar(max) = CONVERT(varchar(max), @member),
        @group_varchar varchar(max) = CONVERT(varchar(max), @group);
IF DATALENGTH(@member_varchar) > 30 OR DATALENGTH(@group_varchar) > 30
    OR CONVERT(varbinary(max), @member) <>
       CONVERT(varbinary(max), CONVERT(nvarchar(max), @member_varchar))
    OR CONVERT(varbinary(max), @group) <>
       CONVERT(varbinary(max), CONVERT(nvarchar(max), @group_varchar))
    THROW 50006, 'Invalid insurance identifier.', 1;
EXEC api.usp_Insurance_Save
    @ActingUserId = %s, @PatientId = %s, @PayerId = %s, @MemberId = @member_varchar,
    @SubscriberRelationship = %s, @CoverageRank = %s, @EffectiveDate = %s,
    @InsuranceId = %s, @GroupNumber = @group_varchar, @EndDate = %s,
    @IsActive = %s, @ChangeReason = %s, @SavedInsuranceId = @saved OUTPUT;
SELECT @saved AS SavedInsuranceId;
"""
_PROVIDERS_SQL = "EXEC api.usp_Provider_List @ActingUserId = %s;"
_PROVIDER_COLUMNS = ("StaffUserId", "FirstName", "LastName", "Credentials")
_CHECK_IN_SQL = """
SET NOCOUNT ON;
DECLARE @new int;
EXEC api.usp_Encounter_CheckIn
    @ActingUserId = %s, @PatientId = %s, @ProviderStaffUserId = %s,
    @NewEncounterId = @new OUTPUT;
SELECT @new AS NewEncounterId;
"""


class FrontDeskOperation(StrEnum):
    """Fixed audit labels for Django's Front Desk operations."""

    CONTACT = "FrontDesk_Contact"
    INSURANCE = "FrontDesk_Insurance"
    CHECK_IN = "FrontDesk_CheckIn"


class FrontDeskError(Exception):
    """A Front Desk operation failed with a message safe to show to staff."""


class FrontDeskDenied(FrontDeskError):
    """The actor cannot use the operation."""


class FrontDeskRoleDenied(FrontDeskDenied):
    """A signed-in, active staff actor has the wrong role for this service."""


class FrontDeskInvalid(FrontDeskError):
    """One or more inputs were rejected."""


class FrontDeskNotFound(FrontDeskError):
    """The record was not found in the requested scope."""


class FrontDeskStale(FrontDeskError):
    """The supplied contact version is out of date."""


class FrontDeskConflict(FrontDeskError):
    """The record's current state prevents the operation."""


class FrontDeskUnavailable(FrontDeskError):
    """The procedure could not return a complete, expected result."""


def _is_id(value):
    return type(value) is int and 0 < value <= 2_147_483_647


@sensitive_variables()
def _active_staff_id(actor):
    if (
        not isinstance(actor, StaffUser)
        or not actor.is_authenticated
        or not actor.is_active
        or not _is_id(actor.pk)
    ):
        raise FrontDeskDenied(_DENIED)
    return actor.pk


@sensitive_variables()
def _actor_id(actor):
    staff_id = _active_staff_id(actor)
    if actor.role_code != Role.FRONT_DESK:
        raise FrontDeskRoleDenied(_DENIED)
    return staff_id


@sensitive_variables()
def _valid_text(value, width, *, optional=False):
    if value is None:
        return optional
    if not isinstance(value, str) or "\0" in value or (not optional and not value.strip()):
        return False
    try:
        return len(value.encode("utf-16-le")) <= width * 2
    except UnicodeEncodeError:
        return False


@sensitive_variables()
def _failure(error, invalid, conflict):
    driver_error = error.__cause__ or error
    number = getattr(driver_error, "native_error", None)
    if number is None and driver_error.args and isinstance(driver_error.args[-1], str):
        match = _ODBC_ERROR_NUMBER.search(driver_error.args[-1])
        if match:
            number = int(match[1])

    if number in (229, 50001):
        return FrontDeskDenied(_DENIED)
    if number == 50003:
        return FrontDeskNotFound(_NOT_FOUND)
    if number == 50004:
        return FrontDeskStale("Contact information changed. Reload it and try again.")
    if number == 50005 and conflict:
        return FrontDeskConflict(conflict)
    if number == 50006 and invalid:
        return FrontDeskInvalid(invalid)
    return FrontDeskUnavailable(_UNAVAILABLE)


@sensitive_variables()
def _execute(sql, params, *, columns=(), invalid=None, conflict=None, alias="rt_frontdesk"):
    sets = []
    try:
        connection = connections[alias]
        # Audit and data must commit under the procedure's own transaction.
        if connection.in_atomic_block or not connection.get_autocommit():
            raise FrontDeskUnavailable(_UNAVAILABLE)

        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            while True:
                if cursor.description:
                    names = tuple(column[0] for column in cursor.description)
                    sets.append((names, cursor.fetchall()))
                if not cursor.nextset():
                    break
    except (ConnectionDoesNotExist, ImproperlyConfigured):
        failure = FrontDeskUnavailable(_UNAVAILABLE)
    except Error as error:
        failure = (
            _failure(error, invalid, conflict) if alias == "rt_frontdesk" else FrontDeskUnavailable(_UNAVAILABLE)
        )
    else:
        if not columns and not sets:
            return None
        if len(sets) == 1:
            names, rows = sets[0]
            if names == columns and all(len(row) == len(columns) for row in rows):
                return [dict(zip(columns, row)) for row in rows]
        failure = FrontDeskUnavailable(_UNAVAILABLE)

    # Raising outside the handler discards the raw driver exception and its locals.
    raise failure


@sensitive_variables()
def audit_web_role_denial(actor, operation):
    """Record a Django wrong-role refusal using a fixed label and no patient data."""
    staff_id = _active_staff_id(actor)
    if not isinstance(operation, FrontDeskOperation):
        raise ValueError("Choose a Front Desk audit operation.")
    _execute(_WEB_DENIAL_SQL, ("AccessDenied", "Denied", staff_id, operation.value), alias="default")


@sensitive_variables()
def _output_id(rows, name):
    if len(rows) != 1 or not _is_id(rows[0][name]):
        raise FrontDeskUnavailable(_UNAVAILABLE)
    return rows[0][name]


@sensitive_variables()
def get_patient(actor, *, patient_id):
    """Read the selected patient's contact fields and opaque contact version."""
    actor_id = _actor_id(actor)
    if not _is_id(patient_id):
        raise FrontDeskInvalid("Choose a valid patient.")
    rows = _execute(_PATIENT_SQL, (actor_id, patient_id), columns=_PATIENT_COLUMNS)
    if len(rows) != 1 or rows[0]["PatientId"] != patient_id:
        raise FrontDeskUnavailable(_UNAVAILABLE)
    version = rows[0]["RowVer"]
    if not isinstance(version, (bytes, bytearray, memoryview)) or len(bytes(version)) != 8:
        raise FrontDeskUnavailable(_UNAVAILABLE)
    rows[0]["RowVer"] = bytes(version)
    return {key: rows[0][key] for key in _CONTACT_COLUMNS}


@sensitive_variables()
def update_contact(
    actor, *, patient_id, row_version, first_name, last_name, middle_name,
    address_line1, city, state_code, postal_code, phone, address_line2=None, change_reason=None,
):
    """Save contact information against the binary RowVer from get_patient."""
    actor_id = _actor_id(actor)
    if not _is_id(patient_id):
        raise FrontDeskInvalid("Choose a valid patient.")
    if not isinstance(row_version, bytes) or len(row_version) != 8:
        raise FrontDeskInvalid("Reload the contact information before saving.")
    if not (
        _valid_text(first_name, 50)
        and _valid_text(last_name, 60)
        and _valid_text(address_line1, 100)
        and _valid_text(city, 60)
        and isinstance(state_code, str) and re.fullmatch(r"[A-Z]{2}", state_code)
        and isinstance(postal_code, str) and re.fullmatch(r"[0-9]{5}(?:-[0-9]{4})?", postal_code)
        and isinstance(phone, str) and re.fullmatch(r"[0-9]{10}", phone)
        and _valid_text(middle_name, 50, optional=True)
        and _valid_text(address_line2, 100, optional=True)
        and _valid_text(change_reason, 200, optional=True)
    ):
        raise FrontDeskInvalid(_INVALID_CONTACT)

    _execute(
        _UPDATE_CONTACT_SQL,
        (actor_id, patient_id, row_version, first_name, last_name, address_line1, city, state_code,
         postal_code, phone, middle_name, address_line2, change_reason),
        invalid=_INVALID_CONTACT,
    )


@sensitive_variables()
def list_payers(actor):
    return _execute(_PAYERS_SQL, (_actor_id(actor),), columns=_PAYER_COLUMNS)


@sensitive_variables()
def list_insurance(actor, *, patient_id):
    actor_id = _actor_id(actor)
    if not _is_id(patient_id):
        raise FrontDeskInvalid("Choose a valid patient.")
    return _execute(_INSURANCE_SQL, (actor_id, patient_id), columns=_INSURANCE_COLUMNS)


@sensitive_variables()
def save_insurance(
    actor, *, patient_id, payer_id, member_id, subscriber_relationship, coverage_rank,
    effective_date, insurance_id=None, group_number=None, end_date=None, is_active=True,
    change_reason=None,
):
    """Create or update a plan scoped to patient_id and return its insurance ID."""
    actor_id = _actor_id(actor)
    if not _is_id(patient_id):
        raise FrontDeskInvalid("Choose a valid patient.")
    if not (
        _is_id(payer_id)
        and (insurance_id is None or _is_id(insurance_id))
        and _valid_text(member_id, 30)
        and _valid_text(group_number, 30, optional=True)
        and subscriber_relationship in ("Self", "Spouse", "Child", "Other")
        and type(coverage_rank) is int and coverage_rank in (1, 2)
        and type(effective_date) is date
        and (end_date is None or (type(end_date) is date and end_date >= effective_date))
        and type(is_active) is bool
        and _valid_text(change_reason, 200, optional=True)
    ):
        raise FrontDeskInvalid(_INVALID_INSURANCE)

    rows = _execute(
        _SAVE_INSURANCE_SQL,
        (member_id, group_number, actor_id, patient_id, payer_id, subscriber_relationship,
         coverage_rank, effective_date, insurance_id, end_date, is_active, change_reason),
        columns=("SavedInsuranceId",), invalid=_INVALID_INSURANCE, conflict=_INSURANCE_CONFLICT,
    )
    saved_id = _output_id(rows, "SavedInsuranceId")
    if insurance_id is not None and saved_id != insurance_id:
        raise FrontDeskUnavailable(_UNAVAILABLE)
    return saved_id


@sensitive_variables()
def list_providers(actor):
    return _execute(_PROVIDERS_SQL, (_actor_id(actor),), columns=_PROVIDER_COLUMNS)


@sensitive_variables()
def check_in(actor, *, patient_id, provider_staff_user_id):
    """Open today's encounter in the database's practice time zone."""
    actor_id = _actor_id(actor)
    if not _is_id(patient_id):
        raise FrontDeskInvalid("Choose a valid patient.")
    if not _is_id(provider_staff_user_id):
        raise FrontDeskInvalid(_INVALID_PROVIDER)
    rows = _execute(
        _CHECK_IN_SQL, (actor_id, patient_id, provider_staff_user_id),
        columns=("NewEncounterId",), invalid=_INVALID_PROVIDER, conflict=_CHECK_IN_CONFLICT,
    )
    return _output_id(rows, "NewEncounterId")
