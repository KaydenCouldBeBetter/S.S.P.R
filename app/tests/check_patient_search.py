"""Exercise US-07 through real MFA sessions and the disposable SQL Server ledger.

The test client uses the normal Django views and runtime connections. The deploy
connection only reads the seeded fixture and audit evidence.
Run through scripts/setup_local.sh db_lab2_test.
"""
import os
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_patient_search writes test accounts and runs only with DB_NAME=db_lab2_test")

django.setup()

from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.db import connections  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402
from django.utils.html import escape  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL patient search {description}")
    print(f"PASS patient search {description}")


with connections["deploy"].cursor() as cursor:
    cursor.execute("SELECT TOP (1) LastName, Phone FROM clinical.Patient WHERE Phone IS NOT NULL ORDER BY PatientId")
    patient = cursor.fetchone()
    check(patient is not None, "has a seeded synthetic patient with a phone number")
    last_name, phone = patient
    cursor.execute("SELECT COUNT(*) FROM clinical.Patient WHERE Phone = %s", [phone])
    match_count = min(cursor.fetchone()[0], 50)


def verify_search(role, expected_status, expected_audit):
    username = f"lookup_{secrets.token_hex(8)}"
    password = secrets.token_urlsafe(24)
    actor = StaffUser.objects.create_user(username, password, role_code=role)
    client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    login_url = reverse("account_login")
    search_url = reverse("patients:search")
    enrollment_url = reverse("mfa_activate_totp")
    challenge_url = reverse("mfa_authenticate")

    def post(url, **fields):
        token = client.cookies["csrftoken"].value
        return client.post(url, {**fields, "csrfmiddlewaretoken": token})

    def code():
        return format_hotp_value(hotp_value(secret, int(time.time()) // 30))

    def search_events():
        with connections["deploy"].cursor() as cursor:
            cursor.execute(
                "SELECT EventType, Outcome, ObjectType, Detail, PatientId, ObjectId, ClientIp "
                "FROM audit.AuditEvent WHERE StaffUserId = %s "
                "AND EventType IN ('Search', 'AccessDenied')",
                [actor.pk],
            )
            return [tuple(row) for row in cursor.fetchall()]

    client.get(login_url)
    post(login_url, login=username, password=password)
    blocked = post(search_url, phone=phone)
    check(blocked.status_code == 302 and blocked.url == enrollment_url, f"blocks {role} before MFA enrollment")

    client.get(enrollment_url)
    post(reverse("account_reauthenticate"), password=password)
    enrollment = client.get(enrollment_url)
    secret = client.session.get("mfa.totp.secret")
    check(enrollment.status_code == 200 and bool(secret), f"opens authenticator setup for {role}")
    check(post(enrollment_url, code=code()).status_code == 302, f"enrolls the authenticator for {role}")
    post(reverse("account_logout"))

    pending = post(login_url, login=username, password=password)
    check(pending.status_code == 302 and pending.url == challenge_url, f"requires the authenticator at sign-in for {role}")
    blocked = post(search_url, phone=phone)
    check(blocked.status_code == 302 and blocked.url.startswith(login_url), f"blocks {role} during the MFA challenge")
    check(not search_events(), f"pre-MFA requests create no search audit events for {role}")

    completed = post(challenge_url, code=code())
    check(completed.status_code == 302 and completed.url == "/", f"completes MFA sign-in for {role}")
    landing = client.get(completed.url, follow=True)
    # The Practice Manager has no search grant, so their home is Reports (Wave D, D1).
    home_url = reverse("reports:index") if role == Role.PRACTICE_MANAGER else search_url
    check(
        landing.status_code == 200 and landing.redirect_chain == [(home_url, 302)],
        f"lands on the role's home page after MFA for {role}",
    )

    rejected = client.post(search_url, {"phone": phone})
    check(rejected.status_code == 403 and not search_events(), f"refuses search without CSRF and writes no search audit for {role}")
    response = post(search_url, phone=phone)
    check(
        response.status_code == expected_status and "no-store" in response.get("Cache-Control", ""),
        f"returns HTTP {expected_status} with no-store for {role}",
    )
    if expected_status == 200:
        table_body = response.content.partition(b"<tbody>")[2].partition(b"</tbody>")[0]
        check(
            escape(last_name.upper()).encode() in table_body and table_body.count(b"<tr>") == match_count,
            "renders the seeded patient and all returned rows for Front Desk",
        )
    else:
        check(b"Search results" not in response.content, "renders no patient results for Practice Manager")

    check(search_events() == [(*expected_audit, None, None, None)], f"writes exactly one minimal ledger entry for {role}")


verify_search(Role.FRONT_DESK, 200, ("Search", "Success", "Patient", f"results={match_count}"))
verify_search(Role.PRACTICE_MANAGER, 403, ("AccessDenied", "Denied", "Patient_Search", None))
