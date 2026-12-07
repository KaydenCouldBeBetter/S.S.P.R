"""Verify staff mutations and ledger entries on the disposable SQL Server."""

import os
import secrets
import sys
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_staff_admin writes synthetic accounts and runs only with DB_NAME=db_lab2_test")

django.setup()

from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.db import connections  # noqa: E402
from django.test import Client, RequestFactory  # noqa: E402
from django.urls import reverse  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts import staff_admin  # noqa: E402
from accounts.models import Role, StaffLockoutWindow, StaffUser  # noqa: E402


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL staff admin {description}")
    print(f"PASS staff admin {description}")


def actor(role):
    user = StaffUser.objects.db_manager("deploy").create_user(
        f"staff_admin_check_{secrets.token_hex(8)}", role_code=role,
    )
    request = RequestFactory().post("/", REMOTE_ADDR="192.0.2.20")
    request.user = user
    return request


def events(staff_user):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(
            "SELECT EventType, Outcome, ObjectType, ObjectId, PatientId, Detail "
            "FROM audit.AuditEvent WHERE StaffUserId = %s ORDER BY AuditEventId",
            [staff_user.pk],
        )
        return [tuple(row) for row in cursor.fetchall()]


admin = actor(Role.SYSTEM_ADMIN)
billing = actor(Role.BILLING)
username = f"new_staff_check_{secrets.token_hex(8)}"
receipt = staff_admin.create_staff_account(admin, username=username, role_code=Role.FRONT_DESK)
target = StaffUser.objects.get(pk=receipt.staff_id)
temporary = receipt.take_temporary_password()
check(
    bool(temporary) and target.check_password(temporary) and target.password != temporary
    and target.must_change_password and target.role_code == Role.FRONT_DESK
    and receipt.take_temporary_password() is None,
    "creates a single-role account with a hashed temporary credential handed off once",
)
check(events(admin.user) == [("AccountCreated", "Success", "StaffUser", target.pk, None, None)],
      "commits the account and its minimal creation audit before handoff")

try:
    staff_admin.disable_staff_account(billing, target_id=target.pk)
except staff_admin.StaffAdminDenied:
    target.refresh_from_db()
    check(target.is_active and not events(billing.user), "refuses a Billing mutation without changing the account")
else:
    check(False, "refuses a Billing mutation without changing the account")

now = timezone.now()
StaffLockoutWindow.objects.create(
    username=target.username, failures=[now.timestamp()] * 5,
    locked_until=now + timedelta(minutes=15), expires_at=now + timedelta(minutes=15),
)
check(staff_admin.unlock_staff_account(admin, target_id=target.pk)
      and not StaffLockoutWindow.objects.filter(username=target.username).exists()
      and not staff_admin.unlock_staff_account(admin, target_id=target.pk),
      "clears the targeted password lockout once")
check(events(admin.user)[-1] == ("AccountChanged", "Success", "StaffUnlock", target.pk, None, None),
      "records the target on the unlock ledger event")


def fail_after_audit(execute, sql, params, many, context):
    if "EXEC audit.usp_LogSecurityEvent" in sql:
        sql += " THROW 50006, 'Synthetic audit failure.', 1;"
    return execute(sql, params, many, context)


before = events(admin.user)
try:
    with connections["default"].execute_wrapper(fail_after_audit):
        staff_admin.disable_staff_account(admin, target_id=target.pk)
except staff_admin.StaffAdminUnavailable:
    target.refresh_from_db()
    check(target.is_active and target.disabled_by_id is None and events(admin.user) == before,
          "rolls back both a disable and its ledger insert on a late SQL audit failure")
else:
    check(False, "rolls back both a disable and its ledger insert on a late SQL audit failure")

check(staff_admin.disable_staff_account(admin, target_id=target.pk)
      and not staff_admin.disable_staff_account(admin, target_id=target.pk),
      "disables the staff account once")
target.refresh_from_db()
check(not target.is_active and target.disabled_by_id == admin.user.pk and target.disabled_at is not None,
      "stores the administrator and time on the disabled account")
check(events(admin.user) == [
    ("AccountCreated", "Success", "StaffUser", target.pk, None, None),
    ("AccountChanged", "Success", "StaffUnlock", target.pk, None, None),
    ("AccountDisabled", "Success", "StaffUser", target.pk, None, None),
], "records one minimal success ledger event for each mutation")


def post(client, url, **data):
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


username = f"first_signin_check_{secrets.token_hex(8)}"
created = staff_admin.create_staff_account(admin, username=username, role_code=Role.FRONT_DESK)
new_staff = StaffUser.objects.get(pk=created.staff_id)
temporary_password = created.take_temporary_password()
chosen_password = secrets.token_urlsafe(24)
bad_audit_password = secrets.token_urlsafe(24)
client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
login = reverse("account_login")
password_change = reverse("account_change_password")
enrollment = reverse("mfa_activate_totp")
search = reverse("patients:search")
client.get(login)
pending = post(client, login, login=username, password=temporary_password)
check(pending.status_code == 302 and pending.url == password_change
      and client.get(search).url == password_change and client.get(enrollment).url == password_change,
      "requires the temporary-password change before patient search or MFA enrollment")
previous_session = client.session.session_key
client.get(password_change)
check(client.post(password_change, {
    "oldpassword": temporary_password, "password1": chosen_password, "password2": chosen_password,
}).status_code == 403, "requires CSRF for the temporary-password change")

with connections["default"].execute_wrapper(fail_after_audit):
    rejected = post(client, password_change, oldpassword=temporary_password,
                    password1=bad_audit_password, password2=bad_audit_password)
new_staff.refresh_from_db()
check(rejected.status_code == 503 and new_staff.must_change_password
      and new_staff.check_password(temporary_password)
      and not any(event[0] == "AccountChanged" for event in events(new_staff))
      and b"Synthetic audit failure." not in rejected.content,
      "rolls back the password, first-change flag and ledger when audit fails")
changed = post(client, password_change, oldpassword=temporary_password,
               password1=chosen_password, password2=chosen_password)
new_staff.refresh_from_db()
check(changed.status_code == 302 and changed.url == enrollment
      and not new_staff.must_change_password and new_staff.check_password(chosen_password)
      and not new_staff.check_password(temporary_password)
      and client.session.session_key != previous_session,
      "commits the new password, clears the flag, and rotates the session")
check([row for row in events(new_staff) if row[0] == "AccountChanged"] == [
    ("AccountChanged", "Success", "StaffUser", new_staff.pk, None, None),
], "records exactly one password-change event with only staff IDs")
check(client.get(search).url == enrollment, "still requires MFA enrollment before protected routes open")
client.get(enrollment)
post(client, reverse("account_reauthenticate"), password=chosen_password)
client.get(enrollment)
seed = client.session["mfa.totp.secret"]
code = format_hotp_value(hotp_value(seed, int(time.time()) // 30))
check(post(client, enrollment, code=code).status_code == 302 and client.get(search).status_code == 200,
      "allows patient search once the new staff member completes MFA enrollment")
check(any(row[0] == "MfaEnrolled" for row in events(new_staff)), "audits the new staff member's MFA enrollment")
