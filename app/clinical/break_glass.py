"""US-20 emergency (break-glass) access through the existing role-scoped, audited procedures.

Why a thin service? SQL owns every rule: the role, the 10-character reason, the four-hour expiry,
one user and one patient per entry. This module only binds parameters and refuses any result
that does not match the documented contract (docs/break-glass.md).
Enke might ask what happens when the entry has expired. The procedure raises 50001 and writes its own
AccessDenied row, and the page shows that access has ended.
"""

from django.views.decorators.debug import sensitive_variables

from accounts.models import Role

from .vitals import (
    VitalsDenied, VitalsInvalid, VitalsUnavailable, _call, _read_result_sets, _role_alias, _valid_id,
)

# The roles that api.usp_BreakGlass_* accept, and the runtime connection each one uses.
BREAK_GLASS_ROLES = {Role.NURSE: "rt_nurse", Role.MEDICAL_ASSISTANT: "rt_ma"}
REASON_MIN = 10
REASON_MAX = 400

_START_SQL = """
SET NOCOUNT ON;
DECLARE @break_glass_id bigint;
EXEC api.usp_BreakGlass_Start
    @ActingUserId = %s, @PatientId = %s, @Reason = %s, @ClientIp = %s, @BreakGlassId = @break_glass_id OUTPUT;
SELECT @break_glass_id AS BreakGlassId;
"""
_CHART_SQL = """
EXEC api.usp_BreakGlass_GetChart @ActingUserId = %s, @PatientId = %s, @BreakGlassId = %s, @ClientIp = %s;
"""
_CHART_RESULT = (
    ("patient", ("PatientId", "MRN", "FirstName", "MiddleName", "LastName", "DateOfBirth", "SexAtBirth", "Phone")),
    ("problems", ("ProblemId", "DiagnosisCode", "Description", "Comment", "OnsetDate")),
    ("medications", ("MedicationId", "DrugName", "DoseAmount", "DoseUnit", "Route", "Frequency", "StartDate",
                     "LastChangedAtUtc", "LastChangedBy")),
    ("allergies", ("AllergyId", "Allergen", "AllergenType", "Reaction", "Severity", "OnsetDate")),
    ("vitals", ("VitalsId", "EncounterId", "TakenAt", "SystolicMmHg", "DiastolicMmHg", "PulseBpm", "TempF",
                "WeightLb", "HeightIn", "SpO2Pct", "RespRatePerMin", "PainScore")),
    ("encounters", ("EncounterId", "CheckInAt", "Status", "SignedAt", "NoteText", "Assessment", "PlanText")),
    ("addenda", ("AddendumId", "EncounterId", "AddendumText", "CreatedAtUtc")),
    ("diagnoses", ("EncounterId", "DiagnosisCode", "Sequence", "Description")),
    ("amendments", ("AmendmentId", "EncounterId", "RequestedOn", "RequestedBy", "TargetDescription",
                    "AmendmentText", "Decision", "DenialReason", "RecordedAtUtc")),
)
_UNAVAILABLE = "Emergency access is temporarily unavailable."


def _valid_entry_id(value):
    return type(value) is int and value > 0


@sensitive_variables()
def clean_reason(value):
    """Trim the reason and check the SQL limits; the message never repeats the text."""
    if not isinstance(value, str):
        raise VitalsInvalid("Enter the reason for emergency access.")
    reason = value.strip()
    try:
        # SQL Server's nvarchar limit counts UTF-16 code units.
        units = len(reason.encode("utf-16-le")) // 2
    except UnicodeEncodeError:
        units = REASON_MAX + 1
    if len(reason) < REASON_MIN:
        raise VitalsInvalid(f"Give a reason of at least {REASON_MIN} characters.")
    if units > REASON_MAX:
        raise VitalsInvalid(f"Keep the reason to {REASON_MAX} characters or fewer.")
    return reason


@sensitive_variables()
def start_access(actor, *, patient_id, reason, client_ip=None):
    """Write the ledger entry and its audit row; return the new break-glass ID."""
    alias = _role_alias(actor, BREAK_GLASS_ROLES)
    if not _valid_id(patient_id):
        raise VitalsInvalid("Choose a patient.")
    reason = clean_reason(reason)
    rows = _call(alias, _START_SQL, (actor.pk, patient_id, reason, client_ip), expected_columns=("BreakGlassId",))
    if len(rows) != 1 or len(rows[0]) != 1 or not _valid_entry_id(rows[0][0]):
        raise VitalsUnavailable(_UNAVAILABLE)
    return rows[0][0]


@sensitive_variables()
def read_chart(actor, *, patient_id, break_glass_id, client_ip=None):
    """Drain and verify all nine result sets of the audited emergency chart."""
    alias = _role_alias(actor, BREAK_GLASS_ROLES)
    if not _valid_id(patient_id) or not _valid_entry_id(break_glass_id):
        raise VitalsDenied("Emergency access has ended.")
    results = _read_result_sets(alias, _CHART_SQL, (actor.pk, patient_id, break_glass_id, client_ip))
    if len(results) != len(_CHART_RESULT):
        raise VitalsUnavailable(_UNAVAILABLE)

    sections = {}
    for (name, expected), (columns, rows) in zip(_CHART_RESULT, results):
        if columns != expected or any(len(row) != len(columns) for row in rows):
            raise VitalsUnavailable(_UNAVAILABLE)
        sections[name] = [dict(zip(columns, row)) for row in rows]
    if len(sections["patient"]) != 1 or sections["patient"][0]["PatientId"] != patient_id:
        raise VitalsUnavailable(_UNAVAILABLE)
    return sections


def audit_denial(actor, client_ip=None):
    """Record a role refusal before any patient or handle is processed. Carries no patient data."""
    _call("default", """
EXEC audit.usp_LogSecurityEvent @EventType = 'AccessDenied', @Outcome = 'Denied',
    @StaffUserId = %s, @ObjectType = 'BreakGlass', @ClientIp = %s;
""", (actor.pk, client_ip))
