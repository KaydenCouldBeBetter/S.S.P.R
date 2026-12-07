"""Verify staff mutations and ledger entries on the disposable SQL Server."""

import os
import secrets
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_staff_admin writes synthetic accounts and runs only with DB_NAME=db_lab2_test")

django.setup()

from django.db import connections  # noqa: E402
from django.test import RequestFactory  # noqa: E402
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
