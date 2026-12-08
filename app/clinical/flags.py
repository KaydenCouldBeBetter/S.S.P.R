"""Use role-scoped flag procedures to keep reconciliations separate from list edits.

Enke might ask why the resolver reads the flag first. The audited projection
binds its immutable patient ID to this workspace before SQL locks the flag.
"""

from django.views.decorators.debug import sensitive_variables

from accounts.models import Role

from .vitals import (
    _READ_ALIASES, _call, _role_alias, _valid_id,
    VitalsConflict, VitalsInvalid, VitalsNotFound, VitalsUnavailable,
)

RAISE_ROLES = tuple(_READ_ALIASES)
_RESOLVE_ALIASES = {role: _READ_ALIASES[role] for role in (Role.NURSE, Role.PROVIDER)}
RESOLVE_ROLES = tuple(_RESOLVE_ALIASES)
FLAG_TYPES = (("Medication", "Medication"), ("Allergy", "Allergy"))
NOTE_LIMIT = 500

_COLUMNS = (
    "FlagId", "PatientId", "EncounterId", "FlagType", "MedicationId", "AllergyId", "LinkedItemName", "Note",
    "RaisedByStaffUserId", "RaisedByName", "RaisedAtUtc", "ResolvedByStaffUserId", "ResolvedByName",
    "ResolvedAtUtc", "ResolutionNote",
)
_RAISE_SQL = """
EXEC api.usp_Flag_Raise @ActingUserId = %s, @PatientId = %s, @EncounterId = %s,
    @FlagType = %s, @MedicationId = %s, @AllergyId = %s, @Note = %s;
"""
_LIST_SQL = """
EXEC api.usp_Flag_List @ActingUserId = %s, @PatientId = %s, @IncludeResolved = %s;
"""
_RESOLVE_SQL = """
EXEC api.usp_Flag_Resolve @ActingUserId = %s, @FlagId = %s, @ResolutionNote = %s;
"""


@sensitive_variables()
def clean_note(value):
    if isinstance(value, str):
        value = value.strip(" \t\n\v\f\r")
        try:
            if 0 < len(value.encode("utf-16-le")) <= NOTE_LIMIT * 2:
                return value
        except UnicodeEncodeError:
            pass
    raise VitalsInvalid("Enter a note of up to 500 characters.")


@sensitive_variables()
def raise_flag(actor, *, patient_id, flag_type, note, encounter_id=None, medication_id=None, allergy_id=None):
    alias = _role_alias(actor, _READ_ALIASES)
    if not _valid_id(patient_id) or any(
        item is not None and not _valid_id(item) for item in (encounter_id, medication_id, allergy_id)
    ):
        raise VitalsInvalid
    if (
        flag_type not in ("Medication", "Allergy")
        or (flag_type == "Medication" and allergy_id is not None)
        or (flag_type == "Allergy" and medication_id is not None)
    ):
        raise VitalsInvalid
    rows = _call(
        alias, _RAISE_SQL, (actor.pk, patient_id, encounter_id, flag_type, medication_id, allergy_id, clean_note(note)),
        expected_columns=("NewFlagId",),
    )
    if len(rows) != 1 or len(rows[0]) != 1 or not _valid_id(rows[0][0]):
        raise VitalsUnavailable
    return rows[0][0]


@sensitive_variables()
def list_flags(actor, *, patient_id, include_resolved=False):
    alias = _role_alias(actor, _READ_ALIASES)
    if not _valid_id(patient_id) or type(include_resolved) is not bool:
        raise VitalsInvalid
    rows = _call(alias, _LIST_SQL, (actor.pk, patient_id, int(include_resolved)), expected_columns=_COLUMNS)
    if any(len(row) != len(_COLUMNS) or row[1] != patient_id for row in rows):
        raise VitalsUnavailable
    return [dict(zip(_COLUMNS, row)) for row in rows]


@sensitive_variables()
def resolve_flag(actor, *, patient_id, flag_id, resolution_note):
    alias = _role_alias(actor, _RESOLVE_ALIASES)
    if not _valid_id(patient_id) or not _valid_id(flag_id):
        raise VitalsInvalid
    note = clean_note(resolution_note)
    flag = next((row for row in list_flags(actor, patient_id=patient_id, include_resolved=True)
                 if row["FlagId"] == flag_id), None)
    if flag is None:
        raise VitalsNotFound
    if flag["ResolvedAtUtc"] is not None:
        raise VitalsConflict
    _call(alias, _RESOLVE_SQL, (actor.pk, flag_id, note))
