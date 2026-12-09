"""Read and save encounter intake through the audited role connections.

Enke might ask how an older browser form is refused. The token preserves
every millisecond of the temporal period start and SQL compares under lock.
"""

from datetime import datetime

from django.views.decorators.debug import sensitive_variables

from .vitals import (
    _READ_ALIASES, _WRITE_ALIASES, _call, _role_alias, _valid_id,
    VitalsInvalid, VitalsUnavailable,
)

ROOMING_STATUSES = ("CheckedIn", "Roomed")
CHIEF_COMPLAINT_LIMIT = 500
INTAKE_NOTES_LIMIT = 2000
CHANGE_REASON_LIMIT = 200
_COLUMNS = ("EncounterId", "PatientId", "Status", "ChiefComplaint", "IntakeNotes", "RowVersion")
_READ_SQL = """
EXEC api.usp_Intake_Get @ActingUserId = %s, @EncounterId = %s;
"""
_SAVE_SQL = """
EXEC api.usp_Intake_Save @ActingUserId = %s, @EncounterId = %s, @RowVersion = %s,
    @ChiefComplaint = %s, @IntakeNotes = %s, @ChangeReason = %s;
"""


@sensitive_variables()
def clean_text(value, limit, *, required=False):
    if isinstance(value, str):
        value = value.strip(" \t\n\v\f\r") or None
    if value is None and not required:
        return None
    if isinstance(value, str):
        try:
            if len(value.encode("utf-16-le")) <= limit * 2:
                return value
        except UnicodeEncodeError:
            pass
    raise VitalsInvalid("Check the length of the intake fields.")


def clean_version(value):
    if isinstance(value, str) and len(value) == 23:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            pass
        else:
            if parsed.tzinfo is None and parsed.isoformat(timespec="milliseconds") == value:
                return value
    raise VitalsInvalid("Reload the encounter before saving intake.")


@sensitive_variables()
def get_intake(actor, *, patient_id, encounter_id):
    alias = _role_alias(actor, _READ_ALIASES)
    if not _valid_id(patient_id) or not _valid_id(encounter_id):
        raise VitalsInvalid
    rows = _call(alias, _READ_SQL, (actor.pk, encounter_id), expected_columns=_COLUMNS)
    if len(rows) != 1 or len(rows[0]) != len(_COLUMNS) or tuple(rows[0][:2]) != (encounter_id, patient_id):
        raise VitalsUnavailable
    result = dict(zip(_COLUMNS, rows[0]))
    version = result["RowVersion"]
    if not isinstance(version, datetime) or version.tzinfo is not None or version.microsecond % 1000:
        raise VitalsUnavailable
    result["RowVersion"] = version.isoformat(timespec="milliseconds")
    return result


@sensitive_variables()
def save_intake(actor, *, encounter_id, row_version, chief_complaint, intake_notes=None, change_reason=None):
    alias = _role_alias(actor, _WRITE_ALIASES)
    if not _valid_id(encounter_id):
        raise VitalsInvalid
    _call(alias, _SAVE_SQL, (
        actor.pk, encounter_id, clean_version(row_version), clean_text(chief_complaint, CHIEF_COMPLAINT_LIMIT, required=True),
        clean_text(intake_notes, INTAKE_NOTES_LIMIT), clean_text(change_reason, CHANGE_REASON_LIMIT),
    ))
