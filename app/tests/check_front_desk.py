"""Verify the Front Desk service and Django workspace against the disposable SQL Server."""
import os
import secrets
import sys
import time
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_front_desk writes synthetic fixtures and runs only with DB_NAME=db_lab2_test")

django.setup()

from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.db import connections  # noqa: E402

from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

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


def actor(role, password=None):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"front_desk_test_{secrets.token_hex(8)}", password=password, role_code=role,
    )


def patient(staff, *, active=True, last_name="Synthetic"):
    return query(
        "INSERT clinical.Patient (FirstName, MiddleName, LastName, DateOfBirth, SexAtBirth, AddressLine1, "
        "City, StateCode, PostalCode, Phone, ModifiedByStaffUserId, IsActive) OUTPUT inserted.PatientId "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        "Test", "Fixture", last_name, date(1990, 1, 2), "U", "1 Example Road",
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


def browser_post(client, url, **data):
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def sign_in(role, protected_url):
    password = secrets.token_urlsafe(24)
    staff = actor(role, password)
    client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    login = reverse("account_login")
    enrollment = reverse("mfa_activate_totp")
    client.get(login)
    pending = browser_post(client, login, login=staff.username, password=password)
    check(pending.status_code == 302 and pending.url == enrollment
          and client.get(protected_url).url == enrollment, f"requires MFA before opening the workspace for {role}")
    client.get(enrollment)
    browser_post(client, reverse("account_reauthenticate"), password=password)
    client.get(enrollment)
    secret = client.session["mfa.totp.secret"]
    code = format_hotp_value(hotp_value(secret, int(time.time()) // 30))
    check(browser_post(client, enrollment, code=code).status_code == 302, f"enrolls MFA for {role}")
    return staff, client


last_name = f"Synthetic{secrets.token_hex(8)}"
selected_patient = patient(clerk, last_name=last_name)
workspace = reverse("patients:front_desk", kwargs={"patient_id": selected_patient})
web_clerk, client = sign_in(Role.FRONT_DESK, workspace)
search = reverse("patients:search")
client.get(search)
result = browser_post(client, search, last_name_prefix=last_name)
check(result.status_code == 200 and workspace.encode() in result.content,
      "links an audited Front Desk search result to its internal-ID workspace")
response = client.get(workspace)
check(response.status_code == 200 and last_name.encode() in response.content
      and "no-store" in response["Cache-Control"]
      and b"Chief complaint" not in response.content,
      "renders the selected workspace privately with no clinical field")

version = bytes(query("SELECT RowVer FROM clinical.Patient WHERE PatientId = %s", selected_patient)[0][0])
contact_data = {
    "action": "contact", "row_version": encode_row_version(version), "address_line1": "3 Example Road",
    "city": "Testville", "state_code": "NY", "postal_code": "00000", "phone": "0000000003",
}
check(client.post(workspace, contact_data).status_code == 403, "refuses a workspace write without CSRF")
invalid_contact = browser_post(client, workspace, **{**contact_data, "phone": "invalid"})
check(invalid_contact.status_code == 400 and b"Enter a 10-digit phone number" in invalid_contact.content,
      "shows contact validation in the workspace")
saved = browser_post(client, workspace, **contact_data)
confirmation = client.get(saved.url) if saved.status_code == 302 else saved
check(saved.status_code == 302 and saved.url == workspace and b"Contact information saved." in confirmation.content
      and query("SELECT AddressLine1, MiddleName FROM clinical.Patient WHERE PatientId = %s", selected_patient)
      == [("3 Example Road", "Fixture")], "saves contact, preserves names, and confirms after redirect")
stale = browser_post(client, workspace, **contact_data)
check(stale.status_code == 409 and b"Contact information changed." in stale.content,
      "shows a stale contact conflict without a second write")

policy_data = {
    "payer_id": payer_id, "member_id": "SYN-WEB", "subscriber_relationship": "Self",
    "coverage_rank": "1", "effective_date": "2026-01-01", "is_active": "on",
}


def policy_submission(key, values):
    return {"action": "insurance", "policy": key, **{f"policy-{key}-{field}": value for field, value in values.items()}}


check(browser_post(client, workspace, **policy_submission("new", policy_data)).status_code == 302,
      "adds insurance through the workspace")
web_insurance = query("SELECT InsuranceId FROM clinical.PatientInsurance WHERE PatientId = %s", selected_patient)
check(len(web_insurance) == 1, "creates one insurance policy")
web_policy_id = web_insurance[0][0]
cross_patient = policy_submission(str(web_policy_id), {
    **policy_data, "insurance_id": insurance_id, "member_id": "SYN-CROSS",
})
check(browser_post(client, workspace, **cross_patient).status_code == 400,
      "refuses a different patient's insurance ID in the HTTP form")
update = policy_submission(str(web_policy_id), {
    **policy_data, "insurance_id": web_policy_id, "member_id": "SYN-WEB-UPDATED",
})
check(browser_post(client, workspace, **update).status_code == 302
      and query("SELECT MemberId FROM clinical.PatientInsurance WHERE InsuranceId = %s", web_policy_id)
      == [("SYN-WEB-UPDATED",)], "updates the selected insurance policy")

check_in_data = {"action": "check_in", "provider_id": provider_id}
completed = browser_post(client, workspace, **check_in_data)
confirmation = client.get(completed.url) if completed.status_code == 302 else completed
check(completed.status_code == 302 and completed.url == workspace and b"Patient checked in." in confirmation.content,
      "checks in the selected patient and confirms after redirect")
repeated = browser_post(client, workspace, **check_in_data)
encounters = query("SELECT EncounterId, Status FROM clinical.Encounter WHERE PatientId = %s", selected_patient)
check(repeated.status_code == 409 and len(encounters) == 1 and encounters[0][1] == "CheckedIn",
      "rejects a repeated check-in and leaves one CheckedIn encounter")
mutations = [row for row in events(web_clerk) if row[0] in ("Create", "Update", "AccessDenied")]
check(mutations == [
    ("Update", "Success", "Patient", selected_patient, selected_patient, None, None),
    ("Create", "Success", "Insurance", selected_patient, web_policy_id, None, None),
    ("Update", "Success", "Insurance", selected_patient, web_policy_id, None, None),
    ("Create", "Success", "Encounter", selected_patient, encounters[0][0], None, None),
], "records exactly the HTTP writes and no denial for the allowed role")

web_billing, denied_client = sign_in(Role.BILLING, workspace)
denied_client.get(search)
result = browser_post(denied_client, search, last_name_prefix=last_name)
check(result.status_code == 200 and workspace.encode() not in result.content,
      "Billing can search without being offered the Front Desk link")
denied = browser_post(denied_client, workspace, **check_in_data)
check(denied.status_code == 403 and last_name.encode() not in denied.content
      and "no-store" in denied["Cache-Control"], "denies a Billing direct check-in with no patient data")
denials = [row for row in events(web_billing) if row[0] == "AccessDenied"]
check(denials == [web_denial], "logs exactly one patient-free denial for the refused HTTP request")


with patch.object(desk, "audit_web_role_denial", side_effect=desk.FrontDeskUnavailable("Synthetic audit failure")):
    unavailable = browser_post(denied_client, workspace, **check_in_data)
check(unavailable.status_code == 503 and b"Synthetic audit failure" not in unavailable.content
      and last_name.encode() not in unavailable.content, "fails closed if the web denial cannot be audited")
