"""Read the chart projection granted to the current clinical role."""

from django.views.decorators.debug import sensitive_variables

from accounts.models import Role

from .vitals import (
    _READ_ALIASES, _call, _read_result_sets, _role_alias, _valid_id,
    VitalsInvalid, VitalsUnavailable,
)

CHART_ROLES = tuple(_READ_ALIASES)

_PATIENT = ("PatientId", "MRN", "FirstName", "MiddleName", "LastName", "DateOfBirth", "SexAtBirth")
_PROBLEM = ("ProblemId", "DiagnosisCode", "Description")
_MEDICATION = ("MedicationId", "DrugName", "DoseAmount", "DoseUnit", "Route", "Frequency")
_ALLERGY = ("AllergyId", "Allergen", "AllergenType", "Reaction", "Severity")
_VITALS = (
    "VitalsId", "TakenAt", "SystolicMmHg", "DiastolicMmHg", "PulseBpm", "TempF", "WeightLb", "HeightIn", "SpO2Pct",
    "RespRatePerMin", "PainScore",
)
_SUMMARY_SQL = """
EXEC api.usp_Patient_GetSummary @ActingUserId = %s, @PatientId = %s;
"""
_ROOMING_SQL = """
EXEC api.usp_Patient_GetRoomingView @ActingUserId = %s, @PatientId = %s;
"""
_SUMMARY_RESULT = (
    ("patient", _PATIENT),
    ("problems", (*_PROBLEM, "Comment", "OnsetDate")),
    ("medications", (*_MEDICATION, "StartDate", "ChangeReason", "LastChangedAtUtc", "LastChangedBy")),
    ("allergies", _ALLERGY),
    ("reviews", ("ListType", "ReviewedAtUtc", "ReviewedBy", "ChangedSinceReview")),
    ("vitals", _VITALS),
    ("note", ("EncounterId", "CheckInAt", "SignedAt", "SignedBy", "NoteText", "Assessment", "PlanText")),
    ("addenda", ("AddendumId", "AddendumText", "CreatedAtUtc", "CreatedBy")),
    ("diagnoses", ("DiagnosisCode", "Description", "Sequence")),
)
_ROOMING_RESULT = (
    ("patient", _PATIENT),
    ("medications", _MEDICATION),
    ("allergies", _ALLERGY),
    ("problems", (*_PROBLEM, "OnsetDate")),
    ("vitals", _VITALS),
    ("plan", ("EncounterId", "CheckInAt", "PlanText")),
)


@sensitive_variables()
def read_chart(actor, *, patient_id):
    """Drain and verify all audited rowsets before returning a chart."""
    alias = _role_alias(actor, _READ_ALIASES)
    if not _valid_id(patient_id):
        raise VitalsInvalid("Choose a patient.")
    if actor.role_code == Role.MEDICAL_ASSISTANT:
        sql, contract = _ROOMING_SQL, _ROOMING_RESULT
    else:
        sql, contract = _SUMMARY_SQL, _SUMMARY_RESULT
    results = _read_result_sets(alias, sql, (actor.pk, patient_id))
    if len(results) != len(contract):
        raise VitalsUnavailable("Chart is temporarily unavailable.")

    sections = {}
    for (name, expected), (columns, rows) in zip(contract, results):
        if columns != expected or any(len(row) != len(columns) for row in rows):
            raise VitalsUnavailable("Chart is temporarily unavailable.")
        if name in ("patient", "note", "plan", "vitals") and len(rows) > 1:
            raise VitalsUnavailable("Chart is temporarily unavailable.")
        sections[name] = [dict(zip(columns, row)) for row in rows]

    if len(sections["patient"]) != 1 or sections["patient"][0]["PatientId"] != patient_id:
        raise VitalsUnavailable("Chart is temporarily unavailable.")
    return sections


def audit_chart_denial(actor):
    """Record a role refusal before a patient ID or handle is processed."""
    _call("default", """
EXEC audit.usp_LogSecurityEvent @EventType = 'AccessDenied', @Outcome = 'Denied',
    @StaffUserId = %s, @ObjectType = 'PatientChart';
""", (actor.pk,))
