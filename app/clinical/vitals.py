"""US-11 vitals through the existing role-scoped, audited procedures."""

import re
from decimal import Context, Decimal

from django.core.exceptions import ImproperlyConfigured
from django.db import Error, connections
from django.utils.connection import ConnectionDoesNotExist
from django.views.decorators.debug import sensitive_variables

from accounts.models import Role, StaffUser

_WRITE_ALIASES = {Role.NURSE: "rt_nurse", Role.MEDICAL_ASSISTANT: "rt_ma"}
_READ_ALIASES = {Role.PROVIDER: "rt_provider", **_WRITE_ALIASES}

_SAVE_SQL = """
SET NOCOUNT ON;
DECLARE @saved_id int;
EXEC api.usp_Vitals_Save
    @ActingUserId = %s, @EncounterId = %s, @VitalsId = %s,
    @SystolicMmHg = %s, @DiastolicMmHg = %s, @PulseBpm = %s,
    @TempF = %s, @WeightLb = %s, @HeightIn = %s, @SpO2Pct = %s,
    @RespRatePerMin = %s, @PainScore = %s, @Position = %s, @VitalsNote = %s,
    @ChangeReason = %s, @SavedVitalsId = @saved_id OUTPUT;
SELECT @saved_id AS SavedVitalsId;
"""
_MARK_ERROR_SQL = """
EXEC api.usp_Vitals_MarkError @ActingUserId = %s, @VitalsId = %s, @Reason = %s;
"""
_ENCOUNTER_SQL = """
EXEC api.usp_Encounter_Get @ActingUserId = %s, @EncounterId = %s;
"""
_ENCOUNTER_COLUMNS = (
    "EncounterId", "PatientId", "CheckInAt", "Status", "ProviderStaffUserId", "ProviderName", "SignedAt", "SignedByName",
)
_LIST_SQL = """
EXEC api.usp_Vitals_List @ActingUserId = %s, @PatientId = %s;
"""
_LIST_COLUMNS = (
    "VitalsId", "EncounterId", "TakenAt", "SystolicMmHg", "DiastolicMmHg", "PulseBpm",
    "TempF", "WeightLb", "HeightIn", "SpO2Pct", "RespRatePerMin", "PainScore", "Position", "VitalsNote",
    "Status", "ChangeReason", "LastChangedBy", "LastChangedAtUtc",
)
POSITIONS = ("Sitting", "Standing", "Lying")
VITALS_NOTE_LIMIT = 200

_DENIED = "You do not have access to this vitals action."
_INVALID = "Enter valid vitals details."
_UNAVAILABLE = "Vitals are temporarily unavailable."
_ODBC_ERROR_NUMBER = re.compile(r"\((-?\d+)\)(?= \(SQL\w+\)|; \[|$)")
_TENTH = Decimal("0.1")


class VitalsDenied(Exception):
    """The actor cannot use this operation."""


class VitalsRoleDenied(VitalsDenied):
    """An active staff member was refused by the service before SQL."""


class VitalsInvalid(Exception):
    """The submitted data does not fit the SQL contract."""


class VitalsNotFound(Exception):
    """The target record could not be found."""


class VitalsConflict(Exception):
    """The operation is invalid in the record's current state."""


class VitalsUnavailable(Exception):
    """The service could not confirm the procedure result."""

    native_error = None


def _valid_id(value):
    return type(value) is int and 0 < value <= 2_147_483_647


@sensitive_variables()
def _role_alias(actor, aliases):
    if (
        not isinstance(actor, StaffUser)
        or not actor.is_authenticated
        or not actor.is_active
        or not _valid_id(actor.pk)
    ):
        raise VitalsDenied(_DENIED)
    alias = aliases.get(actor.role_code)
    if alias is None:
        raise VitalsRoleDenied(_DENIED)
    return alias


@sensitive_variables()
def _integer(value, minimum, maximum):
    if value is not None and (type(value) is not int or not minimum <= value <= maximum):
        raise VitalsInvalid(_INVALID)
    return value


@sensitive_variables()
def _decimal(value, minimum, maximum):
    if value is None:
        return None
    if type(value) not in (int, Decimal):
        raise VitalsInvalid(_INVALID)
    value = Decimal(value)
    if not value.is_finite() or not minimum <= value <= maximum:
        raise VitalsInvalid(_INVALID)
    # Normalize the bound parameter to SQL's scale and reject silent rounding.
    normalized = value.quantize(_TENTH, context=Context(prec=5))
    if value != normalized:
        raise VitalsInvalid(_INVALID)
    return normalized


@sensitive_variables()
def _reason(value, *, required):
    if value is not None:
        if not isinstance(value, str):
            raise VitalsInvalid(_INVALID)
        value = value.strip(" ") or None
        if value is not None:
            try:
                fits = len(value.encode("utf-16-le")) <= 400
            except UnicodeEncodeError:
                fits = False
            if not fits:
                raise VitalsInvalid(_INVALID)
    if required and value is None:
        raise VitalsInvalid("Enter a reason.")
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
        return VitalsDenied(_DENIED)
    if number in (547, 50006):
        return VitalsInvalid(_INVALID)
    if number == 50003:
        return VitalsNotFound("The selected record could not be found.")
    if number in (50004, 50005):
        return VitalsConflict("This action is unavailable in the record's current state.")
    failure = VitalsUnavailable(_UNAVAILABLE)
    failure.native_error = number
    return failure


@sensitive_variables()
def _read_result_sets(alias, sql, params):
    result_sets = []
    try:
        connection = connections[alias]
        # SQL owns the transaction, including its audit row.
        if connection.in_atomic_block or not connection.get_autocommit():
            raise VitalsUnavailable(_UNAVAILABLE)
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            while True:
                if cursor.description:
                    columns = tuple(column[0] for column in cursor.description)
                    result_sets.append((columns, cursor.fetchall()))
                if not cursor.nextset():
                    break
    except (ConnectionDoesNotExist, ImproperlyConfigured):
        failure = VitalsUnavailable(_UNAVAILABLE)
    except Error as error:
        failure = _database_failure(error)
    else:
        return result_sets

    # Raise outside the driver exception handler so diagnostics stay out of the chain.
    raise failure


@sensitive_variables()
def _call(alias, sql, params, *, expected_columns=None):
    results = _read_result_sets(alias, sql, params)
    if expected_columns is None and not results:
        return
    if len(results) == 1 and results[0][0] == expected_columns:
        return results[0][1]
    raise VitalsUnavailable(_UNAVAILABLE)


@sensitive_variables()
def save_vitals(
    actor, *, encounter_id, vitals_id=None, systolic_mmhg=None, diastolic_mmhg=None,
    pulse_bpm=None, temp_f=None, weight_lb=None, height_in=None, spo2_pct=None,
    resp_rate_per_min=None, pain_score=None, position=None, vitals_note=None,
    change_reason=None,
):
    """Create or fully replace a reading's measurements and return its saved ID.

    Measurements use integers or, for the decimal columns, Decimal values.
    Any omitted measurement is SQL NULL, including when correcting a reading.
    """
    alias = _role_alias(actor, _WRITE_ALIASES)
    if not _valid_id(encounter_id) or (vitals_id is not None and not _valid_id(vitals_id)):
        raise VitalsInvalid(_INVALID)
    reason = _reason(change_reason, required=vitals_id is not None)
    systolic = _integer(systolic_mmhg, 50, 300)
    diastolic = _integer(diastolic_mmhg, 20, 200)
    if (systolic is None) != (diastolic is None) or (systolic is not None and systolic <= diastolic):
        raise VitalsInvalid("Enter both blood pressure values with systolic greater than diastolic.")

    measurements = (
        systolic, diastolic, _integer(pulse_bpm, 20, 250),
        _decimal(temp_f, 90, 110), _decimal(weight_lb, 1, 1000), _decimal(height_in, 10, 96),
        _integer(spo2_pct, 50, 100), _integer(resp_rate_per_min, 4, 60), _integer(pain_score, 0, 10),
    )
    if all(value is None for value in measurements):
        raise VitalsInvalid("Enter at least one measurement.")
    if position is not None and position not in POSITIONS:
        raise VitalsInvalid(_INVALID)
    note = _reason(vitals_note, required=False)   # same 200-character, UTF-16 rule as a reason

    rows = _call(
        alias, _SAVE_SQL, (actor.pk, encounter_id, vitals_id, *measurements, position, note, reason),
        expected_columns=("SavedVitalsId",),
    )
    if len(rows) != 1 or len(rows[0]) != 1 or not _valid_id(rows[0][0]):
        raise VitalsUnavailable(_UNAVAILABLE)
    return rows[0][0]


@sensitive_variables()
def mark_vitals_error(actor, *, encounter_id, vitals_id, reason):
    """Mark a reading in error after verifying it belongs to the selected encounter."""
    alias = _role_alias(actor, _WRITE_ALIASES)
    if not _valid_id(encounter_id) or not _valid_id(vitals_id):
        raise VitalsInvalid(_INVALID)
    clean_reason = _reason(reason, required=True)
    rows = _call(alias, _ENCOUNTER_SQL, (actor.pk, encounter_id), expected_columns=_ENCOUNTER_COLUMNS)
    if (len(rows) != 1 or len(rows[0]) != len(_ENCOUNTER_COLUMNS)
            or rows[0][0] != encounter_id or not _valid_id(rows[0][1])):
        raise VitalsUnavailable(_UNAVAILABLE)
    patient_id = rows[0][1]

    # Vital readings cannot move between encounters through the runtime procedures.
    readings = list_vitals(actor, patient_id=patient_id)
    if not any(row["VitalsId"] == vitals_id and row["EncounterId"] == encounter_id for row in readings):
        raise VitalsNotFound("The selected reading does not belong to this encounter.")
    _call(alias, _MARK_ERROR_SQL, (actor.pk, vitals_id, clean_reason))


@sensitive_variables()
def list_vitals(actor, *, patient_id):
    """Return all audited rows for a patient, including entries marked in error."""
    alias = _role_alias(actor, _READ_ALIASES)
    if not _valid_id(patient_id):
        raise VitalsInvalid(_INVALID)
    rows = _call(alias, _LIST_SQL, (actor.pk, patient_id), expected_columns=_LIST_COLUMNS)
    if any(len(row) != len(_LIST_COLUMNS) for row in rows):
        raise VitalsUnavailable(_UNAVAILABLE)
    return [dict(zip(_LIST_COLUMNS, row)) for row in rows]


_PATIENT_SQL = """
EXEC api.usp_Patient_Get @ActingUserId = %s, @PatientId = %s;
"""
_PATIENT_COLUMNS = (
    "PatientId", "MRN", "FirstName", "MiddleName", "LastName", "DateOfBirth", "SexAtBirth",
    "AddressLine1", "AddressLine2", "City", "StateCode", "PostalCode", "Phone", "IsActive",
    "InactiveReason", "RowVer",
)
_VISITS_SQL = """
EXEC api.usp_Encounter_List @ActingUserId = %s, @PatientId = %s;
"""
_VISIT_COLUMNS = _ENCOUNTER_COLUMNS[:-1]


def rooming_patient(actor, *, patient_id):
    """Read the banner and encounter choices with the clinical role connection."""
    alias = _role_alias(actor, _READ_ALIASES)
    if not _valid_id(patient_id):
        raise VitalsInvalid(_INVALID)
    rows = _call(alias, _PATIENT_SQL, (actor.pk, patient_id), expected_columns=_PATIENT_COLUMNS)
    if len(rows) != 1 or len(rows[0]) != len(_PATIENT_COLUMNS) or rows[0][0] != patient_id:
        raise VitalsUnavailable(_UNAVAILABLE)
    visits = _call(alias, _VISITS_SQL, (actor.pk, patient_id), expected_columns=_VISIT_COLUMNS)
    if any(len(row) != len(_VISIT_COLUMNS) or row[1] != patient_id for row in visits):
        raise VitalsUnavailable(_UNAVAILABLE)
    return dict(zip(_PATIENT_COLUMNS, rows[0])), [dict(zip(_VISIT_COLUMNS, row)) for row in visits]


def audit_rooming_denial(actor):
    """Record a web-layer role denial without patient or pregnancy details."""
    _call("default", """
EXEC audit.usp_LogSecurityEvent @EventType = 'AccessDenied', @Outcome = 'Denied',
    @StaffUserId = %s, @ObjectType = 'RoomingVitals';
""", (actor.pk,))
