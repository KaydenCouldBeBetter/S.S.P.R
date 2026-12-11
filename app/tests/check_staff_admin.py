"""Verify staff mutations and ledger entries on the disposable SQL Server."""

import os
import re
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
from django.conf import settings  # noqa: E402
from django.db import connections  # noqa: E402
from django.test import Client, RequestFactory  # noqa: E402
from django.urls import reverse  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts import staff_admin  # noqa: E402
from accounts.audit import SESSION_LAST_ACTIVE, SESSION_STARTED_AT  # noqa: E402
from accounts.models import Role, StaffLockoutWindow, StaffUser  # noqa: E402


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL staff admin {description}")
    print(f"PASS staff admin {description}")


def actor(role, password=None):
    user = StaffUser.objects.db_manager("deploy").create_user(
        f"staff_admin_check_{secrets.token_hex(8)}", password=password, role_code=role,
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
StaffUser.objects.filter(pk=new_staff.pk).update(date_joined=timezone.now() - timedelta(days=30))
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
      "accepts an advance-provisioned credential and gates protected pages until change")
replay_client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
replay_client.get(login)
replay_login = post(replay_client, login, login=username, password=temporary_password)
check(replay_login.status_code == 302 and replay_login.url == login
      and "_auth_user_id" not in replay_client.session,
      "the temporary credential cannot sign in a second session before the password change")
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
    ("AccountChanged", "Success", "StaffPassword", new_staff.pk, None, None),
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

session = client.session
session[SESSION_LAST_ACTIVE] = time.time() - settings.STAFF_IDLE_LOCK_SECONDS - 1
session.save()
lock_url = reverse("session_lock")
blocked = client.get(search)
check(blocked.status_code == 302 and blocked.url.startswith(lock_url + "?"),
      "an idle staff session must reauthenticate before searching")
client.get(blocked.url)
before = events(new_staff)
check(client.post(lock_url, {"password": chosen_password}).status_code == 403 and events(new_staff) == before,
      "requires CSRF before attempting session unlock")
result = post(client, lock_url, password=chosen_password, next=search)
check(result.status_code == 302 and result.url == search
      and events(new_staff)[len(before):] == [("SignIn", "Success", "SessionUnlock", None, None, None)],
      "unlocks with the changed password and logs exactly one patient-free event")



def sign_in_staff(role, destination):
    password = secrets.token_urlsafe(24)
    staff = actor(role, password).user
    browser = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    browser.get(login)
    pending = post(browser, login, login=staff.username, password=password)
    check(pending.status_code == 302 and pending.url == enrollment and browser.get(destination).url == enrollment,
          f"requires MFA before opening staff administration as {role}")
    browser.get(enrollment)
    post(browser, reverse("account_reauthenticate"), password=password)
    browser.get(enrollment)
    secret = browser.session["mfa.totp.secret"]
    otp = format_hotp_value(hotp_value(secret, int(time.time()) // 30))
    check(post(browser, enrollment, code=otp).status_code == 302, f"enrolls the authenticator for {role}")
    return staff, browser


accounts_url = reverse("staff_admin_accounts")
create_url = reverse("staff_admin_create")
web_admin, admin_client = sign_in_staff(Role.SYSTEM_ADMIN, accounts_url)
check(admin_client.get("/").url == accounts_url, "routes a verified System Admin to Accounts")
accounts_page = admin_client.get(accounts_url)
check(accounts_page.status_code == 200 and b"Create account" in accounts_page.content
      and b"Patient search" not in accounts_page.content,
      "shows only staff administration to System Admin")
admin_client.get(create_url)
web_username = f"staff_screen_check_{secrets.token_hex(8)}"
account_form = {
    "username": web_username, "role_code": Role.NURSE, "first_name": "Synthetic", "last_name": "Example",
}
handoff_page = post(admin_client, create_url, **account_form)
credential = re.search(rb'<code id="temporary-password">([A-Za-z0-9_-]+)</code>', handoff_page.content)
check(handoff_page.status_code == 200 and credential is not None and "no-store" in handoff_page["Cache-Control"]
      and not handoff_page.has_header("Location"),
      "shows the temporary password only in the private creation response")
web_target = StaffUser.objects.get(username=web_username)
check(web_target.check_password(credential[1].decode()) and web_target.must_change_password,
      "stores the generated password as a hash with required first change")
repeat_create = post(admin_client, create_url, **account_form)
check(repeat_create.status_code == 400 and credential[1] not in repeat_create.content
      and StaffUser.objects.filter(username=web_username).count() == 1,
      "repeating account creation does not reveal another credential")
detail = reverse("staff_admin_detail", kwargs={"staff_id": web_target.pk})
check(credential[1] not in admin_client.get(detail).content,
      "the credential does not appear on the account detail page")
check([row for row in events(web_admin) if row[0] == "AccountCreated"]
      == [("AccountCreated", "Success", "StaffUser", web_target.pk, None, None)],
      "records the account creation under the signed-in administrator")

disabled_url = reverse("staff_admin_disable", kwargs={"staff_id": new_staff.pk})
waiting = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
initial_admin = staff_admin.create_staff_account(admin, username=f"pending_admin_{secrets.token_hex(8)}",
                                                 role_code=Role.SYSTEM_ADMIN)
pending_admin = StaffUser.objects.get(pk=initial_admin.staff_id)
waiting.get(login)
pending_password = initial_admin.take_temporary_password()
result = post(waiting, login, login=pending_admin.username, password=pending_password)
check(result.status_code == 302 and result.url == password_change
      and waiting.get(create_url).url == password_change,
      "blocks the admin workspace for an administrator awaiting a password change")
legacy = waiting.session
legacy.pop(SESSION_STARTED_AT)
legacy.save()
check(waiting.get(create_url).url == login and "_auth_user_id" not in waiting.session,
      "a pending session without timestamps expires at the protected route")
repeated = post(waiting, login, login=pending_admin.username, password=pending_password)
check(repeated.status_code == 302 and repeated.url == login
      and "_auth_user_id" not in waiting.session and events(pending_admin)[-1][0:2] == ("SignInFailed", "Denied"),
      "a consumed temporary password cannot restart an expired pending session")

locked_client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost", REMOTE_ADDR="192.0.2.55")
locked_client.get(login)
for attempt in range(5):
    failed = post(locked_client, login, login=new_staff.username, password=secrets.token_urlsafe(24))
check(failed.status_code == 429, "locks the staff account after five failed attempts through Django")
check(admin_client.post(accounts_url, {"q": new_staff.username}).status_code == 403,
      "requires CSRF on staff account searches")
locked_list = post(admin_client, accounts_url, status="locked", q=new_staff.username)
check(locked_list.status_code == 200 and b"Locked out" in locked_list.content
      and new_staff.username.encode() in locked_list.content and not locked_list.has_header("Location")
      and locked_list.request["QUERY_STRING"] == "",
      "filters locked accounts without placing the search term in a URL")
unlock_url = reverse("staff_admin_unlock", kwargs={"staff_id": new_staff.pk})
check(admin_client.get(unlock_url).status_code == 200
      and StaffLockoutWindow.objects.filter(username=new_staff.username).exists(),
      "requires a confirmation page before clearing a lockout")
check(post(admin_client, unlock_url).status_code == 302
      and not StaffLockoutWindow.objects.filter(username=new_staff.username).exists(),
      "clears the scoped password lockout through the admin view")
reauthenticated = post(locked_client, login, login=new_staff.username, password=chosen_password)
check(reauthenticated.status_code == 302 and reauthenticated.url == reverse("mfa_authenticate"),
      "allows sign-in after unlock while retaining the MFA challenge")

check(admin_client.get(disabled_url).status_code == 200
      and StaffUser.objects.get(pk=new_staff.pk).is_active,
      "a disable confirmation GET does not change the account")
check(post(admin_client, disabled_url).status_code == 302 and not StaffUser.objects.get(pk=new_staff.pk).is_active,
      "disables the account only after a confirmed POST")
revoked = client.get(search)
check(revoked.status_code == 302 and revoked.url.startswith(login),
      "an open staff session loses access on its next protected request")
check([row for row in events(web_admin) if row[0] in ("AccountCreated", "AccountChanged", "AccountDisabled")] == [
    ("AccountCreated", "Success", "StaffUser", web_target.pk, None, None),
    ("AccountChanged", "Success", "StaffUnlock", new_staff.pk, None, None),
    ("AccountDisabled", "Success", "StaffUser", new_staff.pk, None, None),
], "records the actions through Django with the correct staff IDs")

web_billing, billing_client = sign_in_staff(Role.BILLING, accounts_url)
billing_client.get(search)
denied = post(billing_client, create_url, **account_form)
check(denied.status_code == 403 and web_username.encode() not in denied.content
      and [row for row in events(web_billing) if row[0] == "AccessDenied"]
      == [("AccessDenied", "Denied", "StaffAdmin", None, None, None)],
      "denies Billing and writes exactly one patient-free event")
StaffUser.objects.using("deploy").filter(pk=web_admin.pk).update(role_code=Role.BILLING)
demoted = admin_client.get(accounts_url)
check(demoted.status_code == 403 and events(web_admin)[-1]
      == ("AccessDenied", "Denied", "StaffAdmin", None, None, None),
      "an existing session loses admin access as soon as the role changes")
