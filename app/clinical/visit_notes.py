"""Call the audited SQL Server visit-note procedures with typed inputs."""

from django.views.decorators.debug import sensitive_variables

from accounts.models import Role

from .chart_actions import read_sections, saved_id
from .problems import PROVIDER_ALIAS
from .vitals import (
    VitalsInvalid, VitalsUnavailable, _READ_ALIASES, _VISITS_SQL, _VISIT_COLUMNS,
    _ENCOUNTER_SQL, _ENCOUNTER_COLUMNS, _call, _role_alias, _valid_id,
)

READ_ALIASES = {role: _READ_ALIASES[role] for role in (Role.PROVIDER, Role.NURSE)}
_NOTE = """
EXEC api.usp_Note_Get @ActingUserId = %s, @EncounterId = %s;
"""
_NOTE_COLUMNS = (
    "EncounterId", "Status", "ProviderStaffUserId", "CheckInAt", "SignedAt",
    "NoteText", "Assessment", "PlanText", "RowVer",
)
_ADDENDUM_COLUMNS = ("AddendumId", "AddendumText", "CreatedAtUtc", "CreatedBy")
_DIAGNOSIS_COLUMNS = (
    "DiagnosisCode", "Description", "Sequence", "Status", "ChangeReason", "LastChangedBy", "LastChangedAtUtc",
)
_SAVE_NOTE = """
SET NOCOUNT ON;
DECLARE @saved binary(8);
EXEC api.usp_Note_Save @ActingUserId = %s, @EncounterId = %s,
    @NoteText = %s, @Assessment = %s, @PlanText = %s, @RowVer = %s, @NewRowVer = @saved OUTPUT;
SELECT @saved AS NewRowVer;
"""
_SIGN = """
EXEC api.usp_Encounter_Sign @ActingUserId = %s, @EncounterId = %s, @NoteRowVer = %s;
"""
_SAVE_DIAGNOSIS = """
EXEC api.usp_EncounterDiagnosis_Save @ActingUserId = %s, @EncounterId = %s,
    @DiagnosisCode = %s, @Sequence = %s, @ChangeReason = %s;
"""
_MARK_DIAGNOSIS = """
EXEC api.usp_EncounterDiagnosis_MarkError @ActingUserId = %s, @EncounterId = %s,
    @DiagnosisCode = %s, @Reason = %s;
"""
_ADDENDUM = """
SET NOCOUNT ON;
DECLARE @saved int;
EXEC api.usp_Addendum_Add @ActingUserId = %s, @EncounterId = %s,
    @AddendumText = %s, @NewAddendumId = @saved OUTPUT;
SELECT @saved AS NewAddendumId;
"""
_TAKEOVER = """
EXEC api.usp_Encounter_TakeOver @ActingUserId = %s, @EncounterId = %s, @Reason = %s,
    @ExpectedProviderStaffUserId = %s;
"""


@sensitive_variables()
def list_visits(actor, patient_id):
    alias = _role_alias(actor, READ_ALIASES)
    if not _valid_id(patient_id):
        raise VitalsInvalid
    visits, = read_sections(alias, _VISITS_SQL, (actor.pk, patient_id), _VISIT_COLUMNS)
    if any(visit["PatientId"] != patient_id or not _valid_id(visit["EncounterId"]) for visit in visits):
        raise VitalsUnavailable
    return visits


@sensitive_variables()
def read_encounter(actor, patient_id, encounter_id):
    alias = _role_alias(actor, READ_ALIASES)
    if not _valid_id(patient_id) or not _valid_id(encounter_id):
        raise VitalsInvalid
    params = (actor.pk, encounter_id)
    encounters, = read_sections(alias, _ENCOUNTER_SQL, params, _ENCOUNTER_COLUMNS)
    if (len(encounters) != 1 or encounters[0]["EncounterId"] != encounter_id
            or encounters[0]["PatientId"] != patient_id):
        raise VitalsUnavailable
    return encounters[0]


@sensitive_variables()
def read_visit(actor, patient_id, encounter_id):
    encounter = read_encounter(actor, patient_id, encounter_id)
    alias = _role_alias(actor, READ_ALIASES)
    notes, addenda, diagnoses = read_sections(
        alias, _NOTE, (actor.pk, encounter_id), _NOTE_COLUMNS, _ADDENDUM_COLUMNS, _DIAGNOSIS_COLUMNS,
    )
    if len(notes) != 1 or notes[0]["EncounterId"] != encounter_id:
        raise VitalsUnavailable
    if notes[0]["RowVer"] is not None:
        notes[0]["RowVer"] = _row_version(notes[0]["RowVer"])
    return encounter, notes[0], addenda, diagnoses


def _row_version(value):
    if not isinstance(value, (bytes, bytearray, memoryview)) or len(value) != 8:
        raise VitalsUnavailable
    return bytes(value)


@sensitive_variables()
def _write_params(actor, encounter_id, form, fields):
    alias = _role_alias(actor, PROVIDER_ALIAS)
    if not _valid_id(encounter_id) or not form.is_bound or not form.is_valid():
        raise VitalsInvalid
    return alias, (actor.pk, encounter_id, *(form.cleaned_data[field] for field in fields))


@sensitive_variables()
def save_note(actor, encounter_id, form):
    alias, args = _write_params(actor, encounter_id, form, ("note", "assessment", "plan", "row_version"))
    rows = _call(alias, _SAVE_NOTE, args, expected_columns=("NewRowVer",))
    if len(rows) != 1 or len(rows[0]) != 1:
        raise VitalsUnavailable
    return _row_version(rows[0][0])


@sensitive_variables()
def sign(actor, encounter_id, form):
    alias, args = _write_params(actor, encounter_id, form, ("row_version",))
    _call(alias, _SIGN, args)


@sensitive_variables()
def save_diagnosis(actor, encounter_id, form):
    alias, args = _write_params(actor, encounter_id, form, ("diagnosis_code", "sequence", "reason"))
    _call(alias, _SAVE_DIAGNOSIS, args)


@sensitive_variables()
def mark_diagnosis(actor, encounter_id, form):
    alias, args = _write_params(actor, encounter_id, form, ("diagnosis_code", "reason"))
    _call(alias, _MARK_DIAGNOSIS, args)


@sensitive_variables()
def add_addendum(actor, encounter_id, form):
    alias, args = _write_params(actor, encounter_id, form, ("text",))
    return saved_id(alias, _ADDENDUM, args, "NewAddendumId")


@sensitive_variables()
def take_over(actor, encounter_id, form):
    alias, args = _write_params(actor, encounter_id, form, ("reason", "expected_provider"))
    _call(alias, _TAKEOVER, args)
