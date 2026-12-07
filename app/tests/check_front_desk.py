"""Verify the Front Desk service against real SQL Server aliases and ledger rows."""
import os
import secrets
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_front_desk writes synthetic fixtures and runs only with DB_NAME=db_lab2_test")

django.setup()

from django.db import connections  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402
from patients import front_desk as desk  # noqa: E402
from patients.front_desk_forms import (  # noqa: E402
    FrontDeskCheckInForm,
    FrontDeskContactForm,
    FrontDeskInsuranceForm,
    encode_row_version,
)


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL Front Desk {description}")
    print(f"PASS Front Desk {description}")


def query(sql, *params):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()]


def actor(role):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"front_desk_test_{secrets.token_hex(8)}", role_code=role,
    )


def patient(staff, *, active=True):
    return query(
        "INSERT clinical.Patient (FirstName, MiddleName, LastName, DateOfBirth, SexAtBirth, AddressLine1, "
        "City, StateCode, PostalCode, Phone, ModifiedByStaffUserId, IsActive) OUTPUT inserted.PatientId "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        "Test", "Fixture", "Synthetic", date(1990, 1, 2), "U", "1 Example Road",
        "Testville", "NY", "00000", "0000000000", staff.pk, active,
    )[0][0]


def events(staff):
    return query(
        "SELECT EventType, Outcome, ObjectType, PatientId, ObjectId, Detail, ClientIp "
        "FROM audit.AuditEvent WHERE StaffUserId = %s ORDER BY AuditEventId",
        staff.pk,
    )


def refused(staff, error, operation, description):
    before = events(staff)
    try:
        operation()
    except error:
        check(events(staff) == before, description)
    else:
        check(False, description)


clerk = actor(Role.FRONT_DESK)
billing = actor(Role.BILLING)
patient_id = patient(clerk)
other_patient_id = patient(clerk, active=False)

record = desk.get_patient(clerk, patient_id=patient_id)
check(len(record["RowVer"]) == 8 and record["PatientId"] == patient_id, "reads contact and its version")
check(not {"MRN", "SexAtBirth", "InactiveReason"} & record.keys(), "returns only the contact projection")

contact = FrontDeskContactForm({
    "row_version": encode_row_version(record["RowVer"]), "address_line1": "2 Example Road",
    "city": "Testville", "state_code": "ny", "postal_code": "00000", "phone": "0000000001",
})
check(contact.is_valid(), "validates contact input")
contact_fields = {**contact.cleaned_data}
contact_fields.update(first_name=record["FirstName"], last_name=record["LastName"], middle_name=record["MiddleName"])
desk.update_contact(clerk, patient_id=patient_id, **contact_fields)
refused(clerk, desk.FrontDeskStale, lambda: desk.update_contact(clerk, patient_id=patient_id, **contact_fields),
        "rejects the stale contact form without another ledger event")
check(
    query("SELECT AddressLine1 FROM history.Patient WHERE PatientId = %s", patient_id) == [("1 Example Road",)]
    and query("SELECT AddressLine1, MiddleName, ModifiedByStaffUserId FROM clinical.Patient WHERE PatientId = %s",
              patient_id) == [("2 Example Road", "Fixture", clerk.pk)],
    "keeps the previous address, preserves the middle name, and attributes the change",
)

payer_id = desk.list_payers(clerk)[0]["PayerId"]
check(desk.list_insurance(clerk, patient_id=patient_id) == [], "accepts an empty insurance result set")
insurance = FrontDeskInsuranceForm({
    "payer_id": payer_id, "member_id": "SYN-A", "subscriber_relationship": "Self",
    "coverage_rank": "1", "effective_date": "2026-01-01", "is_active": "on",
})
check(insurance.is_valid(), "validates insurance input")
insurance_fields = {**insurance.cleaned_data}
insurance_id = desk.save_insurance(clerk, patient_id=patient_id, **insurance_fields)
refused(clerk, desk.FrontDeskConflict,
        lambda: desk.save_insurance(clerk, patient_id=patient_id, **insurance_fields),
        "rejects a duplicate active coverage rank without a ledger event")
refused(clerk, desk.FrontDeskInvalid,
        lambda: desk.save_insurance(clerk, patient_id=patient_id, **{**insurance_fields, "member_id": "🙂" * 10}),
        "refuses a lossy or oversized varchar identifier without a ledger event")
refused(clerk, desk.FrontDeskInvalid,
        lambda: desk.save_insurance(clerk, patient_id=patient_id, **{**insurance_fields, "group_number": "🙂" * 10}),
        "refuses a lossy or oversized varchar group number without a ledger event")

# Use an accented identifier when the validation database's collation supports it.
member_id = "SYN-Bé"
if query("SELECT CONVERT(nvarchar(30), CONVERT(varchar(30), %s))", member_id) != [(member_id,)]:
    member_id = "SYN-B"
updated_plan = {**insurance_fields, "insurance_id": insurance_id, "member_id": member_id}
refused(clerk, desk.FrontDeskNotFound,
        lambda: desk.save_insurance(clerk, patient_id=other_patient_id, **updated_plan),
        "rejects a policy ID for another patient")
check(desk.save_insurance(clerk, patient_id=patient_id, **updated_plan) == insurance_id,
      "returns the existing policy ID on update")
plan = desk.list_insurance(clerk, patient_id=patient_id)
check(
    len(plan) == 1 and plan[0]["InsuranceId"] == insurance_id and plan[0]["MemberId"] == member_id
    and query("SELECT MemberId FROM history.PatientInsurance WHERE InsuranceId = %s", insurance_id) == [("SYN-A",)],
    "returns the updated policy identifier unchanged and keeps its previous version",
)

check_in = FrontDeskCheckInForm({"provider_id": desk.list_providers(clerk)[0]["StaffUserId"]})
check(check_in.is_valid(), "validates an active provider selection")
provider_id = check_in.cleaned_data["provider_id"]
refused(billing, desk.FrontDeskRoleDenied,
        lambda: desk.check_in(billing, patient_id=patient_id, provider_staff_user_id=provider_id),
        "denies a Billing actor before calling the check-in procedure")
desk.audit_web_role_denial(billing, desk.FrontDeskOperation.CHECK_IN)
web_denial = ("AccessDenied", "Denied", "FrontDesk_CheckIn", None, None, None, None)
check(events(billing) == [web_denial], "logs a Django role refusal without patient data")
refused(clerk, desk.FrontDeskInvalid,
        lambda: desk.check_in(clerk, patient_id=patient_id, provider_staff_user_id=billing.pk),
        "rejects a non-provider without a ledger event")
refused(clerk, desk.FrontDeskConflict,
        lambda: desk.check_in(clerk, patient_id=other_patient_id, provider_staff_user_id=provider_id),
        "rejects an inactive patient without a ledger event")
encounter_id = desk.check_in(clerk, patient_id=patient_id, provider_staff_user_id=provider_id)
refused(clerk, desk.FrontDeskConflict,
        lambda: desk.check_in(clerk, patient_id=patient_id, provider_staff_user_id=provider_id),
        "rejects a repeat check-in without a ledger event")
check(
    query("SELECT EncounterId, Status, ProviderStaffUserId FROM clinical.Encounter WHERE PatientId = %s", patient_id)
    == [(encounter_id, "CheckedIn", provider_id)],
    "returns the ID of the only checked-in encounter",
)
check(
    events(clerk) == [
        (event, "Success", object_type, patient, object_id, None, None)
        for event, object_type, patient, object_id in (
            ("View", "Patient", patient_id, patient_id),
            ("Update", "Patient", patient_id, patient_id),
            ("View", "PayerList", None, None),
            ("View", "Insurance", patient_id, None),
            ("Create", "Insurance", patient_id, insurance_id),
            ("Update", "Insurance", patient_id, insurance_id),
            ("View", "Insurance", patient_id, None),
            ("View", "ProviderList", None, None),
            ("Create", "Encounter", patient_id, encounter_id),
        )
    ],
    "commits the expected minimal success ledger rows",
)
# A stale actor object can pass the application check. SQL still checks the stored role.
billing.role_code = Role.FRONT_DESK
try:
    desk.check_in(billing, patient_id=patient_id, provider_staff_user_id=provider_id)
except desk.FrontDeskDenied:
    check(
        events(billing) == [web_denial, ("AccessDenied", "Denied", "Encounter_CheckIn", None, None, None, None)],
        "the SQL actor guard denies and logs a stale role",
    )
else:
    check(False, "the SQL actor guard denies and logs a stale role")
