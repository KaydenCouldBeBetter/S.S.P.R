"""Shared helpers for HTTP checks that use real staff sessions and SQL fixtures."""

import secrets
import sys
import time
from datetime import date

from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value
from django.db import connections
from django.test import Client
from django.urls import reverse

from accounts.models import StaffUser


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
