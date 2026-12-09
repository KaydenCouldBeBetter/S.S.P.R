"""Bind amendment calls to staff aliases and return only verified SQL results.

Enke might ask which layer checks the encounter belongs to the patient. SQL checks
the relationship before inserting, even if a caller bypasses the form.
"""

from datetime import date

from django.views.decorators.debug import sensitive_variables

from accounts.models import Role

from .chart_actions import read_sections, saved_id
from .vitals import VitalsInvalid, _role_alias, _valid_id

RECORD_ALIASES = {Role.PROVIDER: "rt_provider"}
LIST_ALIASES = {**RECORD_ALIASES, Role.NURSE: "rt_nurse", Role.PRACTICE_MANAGER: "rt_manager"}
DENIAL_GROUNDS = {
    "OutsideOriginator": "Created elsewhere, with no reasonable basis to believe the originator is unavailable",
    "OutsideDesignatedRecordSet": "Outside the designated record set",
    "UnavailableForInspection": "Unavailable for inspection under 45 CFR § 164.524",
    "AccurateAndComplete": "The existing record is accurate and complete",
}
DECISIONS = {"Accepted": "Accept", "Denied": "Deny"}

_RECORD = """
DECLARE @id int;
EXEC api.usp_Amendment_Record @ActingUserId = %s, @PatientId = %s, @EncounterId = %s,
    @RequestedOn = %s, @RequestedBy = %s, @TargetDescription = %s, @AmendmentText = %s,
    @Decision = %s, @DenialReason = %s, @NewAmendmentId = @id OUTPUT;
SELECT @id AS NewAmendmentId;
"""
_LIST = "EXEC api.usp_Amendment_List @ActingUserId = %s, @PatientId = %s;"
_COLUMNS = (
    "AmendmentId", "EncounterId", "RequestedOn", "RequestedBy", "TargetDescription", "AmendmentText",
    "Decision", "DenialReason", "RecordedAtUtc", "RecordedBy",
)


@sensitive_variables()
def _required_text(value, width):
    if isinstance(value, str):
        value = value.strip()
        try:
            if value and "\x00" not in value and len(value.encode("utf-16-le")) <= width * 2:
                return value
        except UnicodeEncodeError:
            pass
    raise VitalsInvalid("Check the amendment request fields.")


@sensitive_variables()
def record_amendment(actor, *, patient_id, encounter_id=None, requested_on, requested_by,
                     target_description, amendment_text, decision, denial_reason=None):
    alias = _role_alias(actor, RECORD_ALIASES)
    if not _valid_id(patient_id) or (encounter_id is not None and not _valid_id(encounter_id)):
        raise VitalsInvalid("Choose a patient and, if applicable, a visit.")
    if type(requested_on) is not date:
        raise VitalsInvalid("Enter a request date.")
    if not isinstance(decision, str) or decision not in DECISIONS:
        raise VitalsInvalid("Choose a decision.")
    denial_reason = None if denial_reason == "" else denial_reason
    if decision == "Denied":
        if not isinstance(denial_reason, str) or denial_reason not in DENIAL_GROUNDS:
            raise VitalsInvalid("Choose a denial ground.")
    elif denial_reason is not None:
        raise VitalsInvalid("Choose a denial ground only for a denied amendment.")
    return saved_id(alias, _RECORD, (
        actor.pk, patient_id, encounter_id, requested_on, _required_text(requested_by, 100),
        _required_text(target_description, 200), _required_text(amendment_text, 2000), decision, denial_reason,
    ), "NewAmendmentId")


@sensitive_variables()
def list_amendments(actor, patient_id):
    alias = _role_alias(actor, LIST_ALIASES)
    if not _valid_id(patient_id):
        raise VitalsInvalid("Choose a patient.")
    rows, = read_sections(alias, _LIST, (actor.pk, patient_id), _COLUMNS)
    for row in rows:
        reason = row["DenialReason"]
        row["DenialLabel"] = DENIAL_GROUNDS.get(reason, reason)
    return rows
