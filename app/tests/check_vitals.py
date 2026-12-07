"""Verify US-11 service calls with real SQL Server roles and synthetic data."""

import os
import secrets
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_vitals writes synthetic fixtures and runs only with DB_NAME=db_lab2_test")

django.setup()

from django.db import connections  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402
from clinical import vitals  # noqa: E402


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL vitals {description}")
    print(f"PASS vitals {description}")


def query(sql, *params):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()]


def staff(role):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"vitals_test_{secrets.token_hex(8)}", role_code=role,
    )


def events(actor):
    return query(
        "SELECT EventType, Outcome, ObjectType, PatientId, ObjectId, Detail "
        "FROM audit.AuditEvent WHERE StaffUserId = %s ORDER BY AuditEventId",
        actor.pk,
    )


def make_encounter():
    return query(
        "INSERT clinical.Encounter (PatientId, ProviderStaffUserId, CheckedInByStaffUserId, ModifiedByStaffUserId) "
        "OUTPUT inserted.EncounterId VALUES (%s, %s, %s, %s)",
        patient_id, provider.pk, clerk.pk, clerk.pk,
    )[0][0]


def refused(actor, error, action, description):
    before = events(actor)
    try:
        action()
    except error:
        check(events(actor) == before, description)
    else:
        check(False, description)


clerk = staff(Role.FRONT_DESK)
medical_assistant = staff(Role.MEDICAL_ASSISTANT)
nurse = staff(Role.NURSE)
provider = staff(Role.PROVIDER)
patient_id = query(
    "INSERT clinical.Patient (FirstName, LastName, DateOfBirth, SexAtBirth, AddressLine1, City, "
    "StateCode, PostalCode, Phone, ModifiedByStaffUserId) OUTPUT inserted.PatientId "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
    "Synthetic", "Rooming Fixture", date(1990, 1, 2), "U", "1 Example Road", "Testville",
    "NY", "00000", "0000000000", clerk.pk,
)[0][0]
encounter_id = make_encounter()
other_encounter_id = make_encounter()
measurement = {
    "systolic_mmhg": 121, "diastolic_mmhg": 79, "pulse_bpm": 72, "temp_f": Decimal("98.6"),
    "weight_lb": Decimal("150.5"), "height_in": Decimal("65.5"), "spo2_pct": 99,
}
record_id = vitals.save_vitals(medical_assistant, encounter_id=encounter_id, **measurement)
check(events(medical_assistant) == [("Create", "Success", "Vitals", patient_id, record_id, None)],
      "MA create returns the same reading ID that the ledger records")
rows = vitals.list_vitals(provider, patient_id=patient_id)
check(len(rows) == 1 and rows[0]["VitalsId"] == record_id and rows[0]["EncounterId"] == encounter_id
      and rows[0]["TempF"] == Decimal("98.6")
      and events(provider) == [("View", "Success", "Vitals", patient_id, None, None)],
      "Provider reads the audited patient-wide row with the correct encounter and decimal value")
refused(provider, vitals.VitalsRoleDenied,
        lambda: vitals.save_vitals(provider, encounter_id=encounter_id, pulse_bpm=72),
        "refuses a Provider write before sending a clinical procedure call")
refused(clerk, vitals.VitalsRoleDenied, lambda: vitals.list_vitals(clerk, patient_id=patient_id),
        "refuses a Front Desk read")
refused(medical_assistant, vitals.VitalsInvalid,
        lambda: vitals.save_vitals(medical_assistant, encounter_id=encounter_id, pulse_bpm=0),
        "rejects an input outside the existing SQL limits without a write audit")
refused(nurse, vitals.VitalsNotFound,
        lambda: vitals.save_vitals(nurse, encounter_id=other_encounter_id,
                                   vitals_id=record_id, pulse_bpm=73, change_reason="Synthetic correction"),
        "rejects correcting a reading from a different encounter")
corrected = vitals.save_vitals(
    nurse, encounter_id=encounter_id, vitals_id=record_id, pulse_bpm=73, change_reason="Synthetic correction",
)
check(corrected == record_id
      and query("SELECT PulseBpm FROM history.Vitals WHERE VitalsId = %s", record_id) == [(72,)]
      and events(nurse) == [("Update", "Success", "Vitals", patient_id, record_id, None)],
      "Nurse corrects the same reading, creates temporal history, and audits the correction")
try:
    vitals.mark_vitals_error(nurse, encounter_id=other_encounter_id, vitals_id=record_id, reason="Synthetic retake")
except vitals.VitalsNotFound:
    check(events(nurse)[-2:] == [
        ("View", "Success", "Encounter", patient_id, other_encounter_id, None),
        ("View", "Success", "Vitals", patient_id, None, None),
    ], "audits both scope reads and refuses a mark-in-error from another encounter")
else:
    check(False, "refuses a mark-in-error from another encounter")

vitals.mark_vitals_error(nurse, encounter_id=encounter_id, vitals_id=record_id, reason="Synthetic duplicate measurement")
try:
    vitals.mark_vitals_error(
        nurse, encounter_id=encounter_id, vitals_id=record_id, reason="Synthetic duplicate measurement",
    )
except vitals.VitalsConflict:
    check(len([event for event in events(nurse) if event[0] == "Update"]) == 2,
          "refuses a repeat mark-in-error without an additional change audit")
else:
    check(False, "refuses a repeat mark-in-error")
marked = vitals.list_vitals(medical_assistant, patient_id=patient_id)
check(len(marked) == 1 and marked[0]["VitalsId"] == record_id and marked[0]["Status"] == "EnteredInError"
      and [event for event in events(nurse) if event[0] == "Update"][-1]
      == ("Update", "Success", "Vitals", patient_id, record_id, None),
      "mark-in-error preserves the original row and records the update")

# A stale role in memory can dispatch to a runtime alias, but the SQL actor check still refuses it.
provider.role_code = Role.NURSE
try:
    vitals.save_vitals(provider, encounter_id=encounter_id, pulse_bpm=72)
except vitals.VitalsDenied:
    check(events(provider)[-1] == ("AccessDenied", "Denied", "Vitals_Save", None, None, None),
          "SQL rechecks the persisted role and records a minimal denial")
else:
    check(False, "SQL rechecks the persisted role and records a minimal denial")
