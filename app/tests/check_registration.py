"""Check US-08 duplicate warnings and fixed override reasons on disposable SQL Server."""
import os
import secrets
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_registration writes synthetic fixtures and runs only with DB_NAME=db_lab2_test")

django.setup()

from django.db import connections  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402
from patients import registration  # noqa: E402


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL registration {description}")
    print(f"PASS registration {description}")


def query(sql, *params):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()]


def new_staff(role):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"registration_test_{secrets.token_hex(8)}", role_code=role
    )


def unused_phone():
    while True:
        candidate = f"000{secrets.randbelow(10_000_000):07d}"
        if not query("SELECT PatientId FROM clinical.Patient WHERE Phone = %s", candidate):
            return candidate


def unused_birth_date():
    # Prior runs leave their synthetic patients in the disposable database.
    while True:
        candidate = date(1901, 1, 1) + timedelta(days=secrets.randbelow(20 * 365))
        if not query("SELECT PatientId FROM clinical.Patient WHERE DateOfBirth = %s", candidate):
            return candidate


def events(staff):
    return query(
        "SELECT EventType, Outcome, ObjectType, PatientId, ObjectId, Detail "
        "FROM audit.AuditEvent WHERE StaffUserId = %s ORDER BY AuditEventId",
        staff.pk,
    )


clerk = new_staff(Role.FRONT_DESK)
billing = new_staff(Role.BILLING)
details = {
    "first_name": "Example", "last_name": f"Synthetic{secrets.token_hex(8)}",
    "date_of_birth": unused_birth_date(), "sex_at_birth": "U",
    "address_line1": "1 Example Road", "city": "Testville", "state_code": "NY",
    "postal_code": "00000", "phone": unused_phone(),
}
created = registration.register_patient(clerk, **details)
check(isinstance(created, registration.RegisteredPatient), "returns an ID for a new patient")
name_case = {**details, "last_name": details["last_name"] + "x", "phone": unused_phone()}
phone_case = {**details, "last_name": "Different", "date_of_birth": unused_birth_date()}
for case, description in (
    (name_case, "warns for a similar surname and matching date of birth"),
    (phone_case, "warns for the same phone with a different surname and date of birth"),
):
    warning = registration.register_patient(clerk, **case)
    check(isinstance(warning, registration.RegistrationMatches)
          and created.patient_id in {match.patient_id for match in warning.matches}, description)
check(query("SELECT COUNT(*) FROM clinical.Patient WHERE ModifiedByStaffUserId = %s", clerk.pk) == [(1,)],
      "duplicate warnings create no additional patient")
audit_before_override = events(clerk)
check(
    audit_before_override[0] == ("Create", "Success", "Patient", created.patient_id, created.patient_id, None)
    and len(audit_before_override) == 3
    and all(
        row[:5] == ("Search", "Success", "DuplicateCheck", None, None)
        and row[5].startswith("results=") and row[5][8:].isdecimal()
        for row in audit_before_override[1:]
    ),
    "records count-only duplicate-search ledger events",
)

try:
    registration.register_patient(clerk, **phone_case, override_reason="Shared household phone")
except registration.PatientRegistrationInvalid:
    check(events(clerk) == audit_before_override, "rejects a raw reason without a ledger event")
else:
    check(False, "rejects a raw reason without a ledger event")

created_ids = {created.patient_id}
expected_override_events = []
for case, reason, expected in (
    (phone_case, registration.RegistrationOverrideReason.SHARED_HOUSEHOLD_PHONE, "Shared household phone"),
    (name_case, registration.RegistrationOverrideReason.VERIFIED_DISTINCT_PATIENT, "Verified distinct patient"),
):
    result = registration.register_patient(clerk, **case, override_reason=reason)
    check(isinstance(result, registration.RegisteredPatient) and result.patient_id not in created_ids,
          "returns a distinct patient ID for an allowed override")
    created_ids.add(result.patient_id)
    expected_override_events.extend([
        ("DuplicateOverride", "Success", "Patient", result.patient_id, result.patient_id, expected),
        ("Create", "Success", "Patient", result.patient_id, result.patient_id, None),
    ])
check(events(clerk) == audit_before_override + expected_override_events,
      "writes only the approved reason in ledger detail and records both creations")

try:
    registration.register_patient(
        billing, **phone_case, override_reason=registration.RegistrationOverrideReason.SHARED_HOUSEHOLD_PHONE
    )
except registration.PatientRegistrationRoleDenied:
    registration.audit_registration_role_denial(billing)
else:
    check(False, "denies a Billing override")
check(events(billing) == [("AccessDenied", "Denied", "Patient_Register", None, None, None)],
      "denies a Billing override with one patient-free ledger event")
