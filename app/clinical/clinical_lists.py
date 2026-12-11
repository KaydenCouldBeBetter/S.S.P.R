"""Medication and allergy reconciliation through audited procedures."""

from datetime import timedelta

from django.views.decorators.debug import sensitive_variables

from accounts.models import Role

from .chart_actions import read_sections, saved_id
from .vitals import (
    VitalsConflict, VitalsInvalid, VitalsNotFound, VitalsUnavailable, _call, _READ_ALIASES, _role_alias, _valid_id,
)

WRITE_ALIASES = {role: _READ_ALIASES[role] for role in (Role.PROVIDER, Role.NURSE)}
MEDICATION_FIELDS = {
    "drug_name": "DrugName", "dose_amount": "DoseAmount", "dose_unit": "DoseUnit",
    "route": "Route", "frequency": "Frequency", "start_date": "StartDate",
    "end_date": "EndDate", "outside_prescriber": "OutsidePrescriber", "status": "Status",
}
ALLERGY_FIELDS = {
    "allergen": "Allergen", "allergen_type": "AllergenType", "reaction": "Reaction",
    "severity": "Severity", "onset_date": "OnsetDate", "status": "Status",
}
_CHANGED = ("ChangeReason", "LastChangedBy", "LastChangedAtUtc", "RowVer")
_LISTS = {
    "medications": (
        "EXEC api.usp_Medication_List @ActingUserId = %s, @PatientId = %s;",
        ("MedicationId", "DrugName", "DoseAmount", "DoseUnit", "Route", "Frequency", "StartDate",
         "EndDate", "Status", "PrescriberStaffUserId", "OutsidePrescriber", *_CHANGED),
    ),
    "allergies": (
        "EXEC api.usp_Allergy_List @ActingUserId = %s, @PatientId = %s;",
        ("AllergyId", *ALLERGY_FIELDS.values(), *_CHANGED),
    ),
}
_MEDICATION_SAVE = """
SET NOCOUNT ON;
DECLARE @saved int;
EXEC api.usp_Medication_Save @ActingUserId = %s, @PatientId = %s, @MedicationId = %s,
    @DrugName = %s, @DoseAmount = %s, @DoseUnit = %s, @Route = %s, @Frequency = %s,
    @StartDate = %s, @EndDate = %s, @OutsidePrescriber = %s, @PrescriberStaffUserId = %s,
    @Status = %s, @ChangeReason = %s, @RowVer = %s, @SavedMedicationId = @saved OUTPUT;
SELECT @saved AS SavedMedicationId;
"""
_ALLERGY_SAVE = """
SET NOCOUNT ON;
DECLARE @saved int;
EXEC api.usp_Allergy_Save @ActingUserId = %s, @PatientId = %s, @AllergyId = %s,
    @Allergen = %s, @AllergenType = %s, @Reaction = %s, @Severity = %s, @OnsetDate = %s,
    @Status = %s, @ChangeReason = %s, @RowVer = %s, @SavedAllergyId = @saved OUTPUT;
SELECT @saved AS SavedAllergyId;
"""
_REVIEW = """
EXEC api.usp_ListReview_Add @ActingUserId = %s, @PatientId = %s, @ListType = %s, @EncounterId = %s;
"""
_HISTORY = """
EXEC api.usp_Medication_History @ActingUserId = %s, @MedicationId = %s;
"""
_HISTORY_COLUMNS = (
    "DrugName", "DoseAmount", "DoseUnit", "Frequency", "Status", "ChangeReason", "ChangedBy", "ChangedAtUtc",
)


@sensitive_variables()
def read_list(actor, patient_id, section):
    alias = _role_alias(actor, _READ_ALIASES)
    if not _valid_id(patient_id) or section not in _LISTS:
        raise VitalsInvalid
    sql, columns = _LISTS[section]
    records, stamps = read_sections(alias, sql, (actor.pk, patient_id), columns, ("ReviewedAtUtc", "ReviewedBy"))
    if len(stamps) > 1:
        raise VitalsUnavailable
    for row in records:
        row["RecordId"] = row[columns[0]]
    stamp = stamps[0] if stamps else None
    if stamp is not None and section == "allergies":
        stamp["ChangedSinceReview"] = changed_since_review(records, stamp["ReviewedAtUtc"])
    return records, stamp


def changed_since_review(records, reviewed_at):
    """True when any allergy row changed at or after the review (the same rule as the summary procedure:
    the review keeps whole seconds, so a change within a second counts as after)."""
    if reviewed_at is None:
        return True
    cutoff = reviewed_at - timedelta(seconds=1)
    return any(row.get("LastChangedAtUtc") is not None and row["LastChangedAtUtc"] > cutoff for row in records)


@sensitive_variables()
def save_entry(actor, patient_id, section, form):
    alias = _role_alias(actor, WRITE_ALIASES)
    if not _valid_id(patient_id) or section not in _LISTS or not form.is_bound or not form.is_valid():
        raise VitalsInvalid
    data = form.cleaned_data
    record_id = form.record["RecordId"] if form.record else None
    if record_id is not None and not _valid_id(record_id):
        raise VitalsInvalid
    tail = (data.get("status", "Active"), data["change_reason"], data.get("row_version"))
    if section == "medications":
        args = tuple(data[name] for name in MEDICATION_FIELDS if name != "status")
        prescriber = form.record["PrescriberStaffUserId"] if form.record else None
        return saved_id(alias, _MEDICATION_SAVE, (actor.pk, patient_id, record_id, *args, prescriber, *tail),
                        "SavedMedicationId")
    args = tuple(data[name] for name in ALLERGY_FIELDS if name != "status")
    try:
        return saved_id(alias, _ALLERGY_SAVE, (actor.pk, patient_id, record_id, *args, *tail), "SavedAllergyId")
    except VitalsUnavailable as error:
        if record_id is None and error.native_error == 2601:
            raise VitalsConflict from None
        raise


def mark_reviewed(actor, patient_id, section, encounter_id=None):
    alias = _role_alias(actor, WRITE_ALIASES)
    types = {"medications": "Medication", "allergies": "Allergy"}
    if (not _valid_id(patient_id) or section not in types
            or (encounter_id is not None and not _valid_id(encounter_id))):
        raise VitalsInvalid
    _call(alias, _REVIEW, (actor.pk, patient_id, types[section], encounter_id))


@sensitive_variables()
def dose_history(actor, patient_id, medication_id):
    alias = _role_alias(actor, _READ_ALIASES)
    if not _valid_id(medication_id):
        raise VitalsInvalid
    records, _ = read_list(actor, patient_id, "medications")
    record = next((row for row in records if row["RecordId"] == medication_id), None)
    if record is None:
        raise VitalsNotFound
    history, = read_sections(alias, _HISTORY, (actor.pk, medication_id), _HISTORY_COLUMNS)
    if not history:
        raise VitalsUnavailable
    return record, list(reversed(history))
