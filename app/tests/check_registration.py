"""Check US-08 duplicate warnings and fixed override reasons on disposable SQL Server."""
import os
import re
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_registration writes synthetic fixtures and runs only with DB_NAME=db_lab2_test")

django.setup()

from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.conf import settings  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402
from django.contrib.sessions.models import Session  # noqa: E402
from django.db import connections  # noqa: E402
from django.db.models import QuerySet  # noqa: E402

from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402
from patients import registration, registration_confirmation  # noqa: E402


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL registration {description}")
    print(f"PASS registration {description}")


def query(sql, *params):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()]


def new_staff(role, password=None):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"registration_test_{secrets.token_hex(8)}", password=password, role_code=role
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


def post(client, url, **data):
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def sign_in(role):
    password = secrets.token_urlsafe(24)
    staff = new_staff(role, password)
    client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    login = reverse("account_login")
    enrollment = reverse("mfa_activate_totp")
    client.get(login)
    pending = post(client, login, login=staff.username, password=password)
    check(pending.status_code == 302 and pending.url == enrollment, f"requires MFA enrollment for {role}")
    client.get(enrollment)
    post(client, reverse("account_reauthenticate"), password=password)
    client.get(enrollment)
    secret = client.session["mfa.totp.secret"]
    code = format_hotp_value(hotp_value(secret, int(time.time()) // 30))
    check(post(client, enrollment, code=code).status_code == 302, f"enrolls MFA for {role}")
    return staff, client


def receipt_from(response):
    match = re.search(rb'name="confirmation" value="([a-z0-9]{32})"', response.content)
    check(response.status_code == 200 and match is not None, "issues a receipt after showing duplicate matches")
    return match[1].decode()


url = reverse("patients:register")
web_clerk, client = sign_in(Role.FRONT_DESK)
search = client.get(reverse("patients:search"))
check(search.status_code == 200 and url.encode() in search.content, "offers registration to Front Desk")
page = client.get(url)
check(page.status_code == 200 and "no-store" in page["Cache-Control"]
      and b"Register patient" in page.content, "renders a private form with an explicit registration action")
web_details = {**details, "date_of_birth": unused_birth_date().isoformat(), "phone": unused_phone()}
check(client.post(url, {**web_details, "action": "review"}).status_code == 403,
      "requires CSRF before registration")
response = post(client, url, **web_details, action="review")
check(response.status_code == 302 and response.url.startswith("/patients/front-desk/") and "?" not in response.url
      and b"Patient registered." in client.get(response.url).content,
      "creates a patient and opens the session-bound workspace")
same_phone_details = {**web_details, "last_name": "Different", "date_of_birth": unused_birth_date().isoformat()}
reason_code = registration.RegistrationOverrideReason.SHARED_HOUSEHOLD_PHONE.name
before = [row for row in events(web_clerk) if row[0] in ("Create", "DuplicateOverride")]
denied = post(client, url, **same_phone_details, action="confirm", reason=reason_code, confirmation="0" * 32)
check(denied.status_code == 409, "requires a prior duplicate warning before accepting an override")
warning = post(client, url, **same_phone_details, action="review")
token = receipt_from(warning)
check(web_details["last_name"].encode() in warning.content and b"Check again and register" in warning.content,
      "shows the matching record and labels the action that can register")
stored = Session.objects.get(session_key=token)
receipt = SessionStore().decode(stored.session_data)
check("_auth_user_id" not in receipt and web_details["phone"] not in str(receipt)
      and web_details["last_name"] not in str(receipt), "keeps patient details out of the confirmation receipt")
receipt_client = Client(HTTP_HOST="localhost")
receipt_client.cookies[settings.SESSION_COOKIE_NAME] = token
check(receipt_client.get(url).status_code == 302
      and Session.objects.get(session_key=token).expire_date == stored.expire_date,
      "a receipt cannot sign in or extend its original expiry if resaved as a session")
real_session = client.session.session_key
not_a_receipt = post(client, url, **same_phone_details, action="confirm", reason=reason_code, confirmation=real_session)
check(not_a_receipt.status_code == 409 and Session.objects.filter(session_key=real_session).exists(),
      "rejects an actual login session key without deleting it")
changed = post(client, url, **{**same_phone_details, "city": "Changed"}, action="confirm",
               reason=reason_code, confirmation=token)
check(changed.status_code == 409, "rejects a confirmation for changed registration details")
wrong_reason = post(client, url, **same_phone_details, action="confirm",
                    reason="Synthetic free text", confirmation=token)
check(wrong_reason.status_code == 400 and b"Synthetic free text" not in wrong_reason.content,
      "rejects a free-text reason without reflecting it")

_, other_clerk = sign_in(Role.FRONT_DESK)
other_clerk.get(url)
stolen = post(other_clerk, url, **same_phone_details, action="confirm", reason=reason_code, confirmation=token)
check(stolen.status_code == 409, "rejects a confirmation belonging to a different staff session")
expired_token = receipt_from(post(client, url, **same_phone_details, action="review"))
Session.objects.filter(session_key=expired_token).update(expire_date=timezone.now())
expired = post(client, url, **same_phone_details, action="confirm", reason=reason_code, confirmation=expired_token)
check(expired.status_code == 409, "rejects an expired confirmation")
confirmed = post(client, url, **same_phone_details, action="confirm", reason=reason_code, confirmation=token)
check(confirmed.status_code == 302 and confirmed.url.startswith("/patients/front-desk/"),
      "accepts the reviewed details with an approved reason")
replayed = post(client, url, **same_phone_details, action="confirm", reason=reason_code, confirmation=token)
check(replayed.status_code == 409, "rejects replay of the same confirmation")
after = [row for row in events(web_clerk) if row[0] in ("Create", "DuplicateOverride")]
check(len(after) == len(before) + 2 and after[-2][0] == "DuplicateOverride"
      and after[-2][-1] == "Shared household phone" and after[-1][0] == "Create",
      "writes one override and one creation for the accepted HTTP confirmation")

# Exercise the same conditional database claim across simultaneous web workers.
login_key = client.session.session_key
parallel_token = registration_confirmation.issue_confirmation(web_clerk.pk, login_key, same_phone_details)
overlapped = Event()
ready_to_delete = Barrier(2, action=overlapped.set)


delete = QuerySet.delete


def overlap_deletes(queryset):
    if queryset.model is Session:
        ready_to_delete.wait(timeout=10)
    return delete(queryset)


def claim():
    try:
        return registration_confirmation.claim_confirmation(
            parallel_token, web_clerk.pk, login_key, same_phone_details,
        )
    finally:
        connections.close_all()


with patch.object(QuerySet, "delete", overlap_deletes):
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(claim)
        second = pool.submit(claim)
        check(sorted((first.result(), second.result())) == [False, True] and overlapped.is_set(),
              "lets only one worker claim a receipt when both reach the delete concurrently")

web_billing, denied_client = sign_in(Role.BILLING)
search = denied_client.get(reverse("patients:search"))
check(search.status_code == 200 and url.encode() not in search.content, "hides the registration link from Billing")
response = denied_client.get(url)
check(response.status_code == 403 and b"Date of birth" not in response.content,
      "denies Billing direct access to registration")
check([row for row in events(web_billing) if row[0] == "AccessDenied"]
      == [("AccessDenied", "Denied", "Patient_Register", None, None, None)],
      "logs exactly one minimal denial for the refused registration route")
