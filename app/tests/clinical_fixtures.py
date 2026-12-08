"""Disposable synthetic fixtures and normal MFA sessions for clinical web checks."""

import os
import secrets
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if os.environ.get("DB_NAME") != "db_lab2_clin":
    sys.exit("Clinical web checks require DB_NAME=db_lab2_clin")

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

import django

django.setup()

from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value
from django.db import connections
from django.test import Client
from django.urls import reverse

from accounts.models import Role, StaffUser
from config.settings.migration_local import DATABASES

if any(config["NAME"] != "db_lab2_clin" for config in (*connections.databases.values(), DATABASES["deploy"])):
    sys.exit("Every clinical test connection must use db_lab2_clin")

# The web requests use the serving aliases. Deploy is for fixtures and ledger evidence.
connections.databases["deploy"] = {**connections.databases["default"], **DATABASES["deploy"]}
failures = 0


def check(condition, description):
    global failures
    failures += not condition
    print(f"{'PASS' if condition else 'FAIL'} {description}")


def finish():
    sys.exit(bool(failures))


def query(sql, *params):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()]


def staff(role, password=None):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"clinical_check_{secrets.token_hex(8)}", password, role_code=role,
        first_name="Synthetic", last_name=role.label,
    )


def patient(clerk):
    return query(
        "INSERT clinical.Patient (FirstName, LastName, DateOfBirth, SexAtBirth, AddressLine1, City, "
        "StateCode, PostalCode, Phone, ModifiedByStaffUserId) OUTPUT inserted.PatientId "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        "Synthetic", "Clinical Fixture", date(1990, 1, 2), "U", "1 Example Road",
        "Testville", "NY", "00000", "0000000000", clerk.pk,
    )[0][0]


def encounter(patient_id, provider, clerk):
    return query(
        "INSERT clinical.Encounter (PatientId, ProviderStaffUserId, CheckedInByStaffUserId, ModifiedByStaffUserId) "
        "OUTPUT inserted.EncounterId VALUES (%s, %s, %s, %s)",
        patient_id, provider.pk, clerk.pk, clerk.pk,
    )[0][0]


def events(actor):
    return query(
        "SELECT EventType, Outcome, ObjectType, PatientId, ObjectId, Detail "
        "FROM audit.AuditEvent WHERE StaffUserId = %s ORDER BY AuditEventId", actor.pk,
    )


def post(client, url, **data):
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def sign_in(role):
    password = secrets.token_urlsafe(24)
    actor = staff(role, password)
    client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    login = reverse("account_login")
    enrollment = reverse("mfa_activate_totp")
    client.get(login)
    response = post(client, login, login=actor.username, password=password)
    check(response.status_code == 302 and response.url == enrollment, f"{role} prompted to enroll MFA")
    client.get(enrollment)
    post(client, reverse("account_reauthenticate"), password=password)
    client.get(enrollment)
    secret = client.session["mfa.totp.secret"]

    def code():
        return format_hotp_value(hotp_value(secret, int(time.time()) // 30))

    check(post(client, enrollment, code=code()).status_code == 302, f"{role} enrolled MFA")
    post(client, reverse("account_logout"))
    client.get(login)
    challenge = reverse("mfa_authenticate")
    response = post(client, login, login=actor.username, password=password)
    check(response.status_code == 302 and response.url == challenge, f"{role} prompted for MFA at login")
    client.get(challenge)
    result = post(client, challenge, code=code())
    check(result.status_code == 302 and "_auth_user_id" in client.session, f"{role} signed in with MFA")
    return actor, client


def open_list(client, patient_id, section):
    client.get(reverse("patients:search"))
    response = post(client, reverse("patients:open_chart"), patient_id=patient_id)
    if response.status_code != 302:
        sys.exit("FAIL open chart through patient selection")
    handle = response.url.rstrip("/").rsplit("/", 1)[1]
    return reverse("patients:chart_section", args=(handle, section))
