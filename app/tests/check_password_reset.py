"""Verify admin-issued password reset through real MFA sessions, CSRF and the disposable SQL Server ledger.

The test client uses the normal URLs and the web connection. The deploy connection only writes synthetic
fixtures. Run with DB_NAME=db_lab2_test and config.settings.validation_local, or against another
disposable db_lab2_<suffix> database. Contract: docs/password-reset.md.
Enke might ask how we know the old password and the old session stop working. The check signs in as the
staff member, resets them as the administrator, then proves the open session is dropped and only the new
temporary password gets in, once.
"""

import html
import os
import re
import secrets
import sys
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote_plus

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if not re.fullmatch(r"db_lab2_[a-z0-9]+", os.environ.get("DB_NAME", "")) or os.environ["DB_NAME"] == "db_lab2_clin":
    sys.exit("check_password_reset writes synthetic accounts and runs only on a disposable db_lab2_<suffix> database")

django.setup()

from allauth.mfa.models import Authenticator  # noqa: E402
from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.db import connections  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts.models import Role, StaffLockoutWindow, StaffResetConfirmation, StaffUser  # noqa: E402

visited = []
login = reverse("account_login")
enrollment = reverse("mfa_activate_totp")
change = reverse("account_change_password")
search = reverse("patients:search")
PASSWORD_PATTERN = rb'<code id="temporary-password">([a-z]+(?:-[a-z]+){3}-\d\d)</code>'


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL password reset {description}")
    print(f"PASS password reset {description}")


def query(sql, *params):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()] if cursor.description else []


def events(user):
    return query(
        "SELECT EventType, Outcome, ObjectType, ObjectId, PatientId, Detail "
        "FROM audit.AuditEvent WHERE StaffUserId = %s ORDER BY AuditEventId", user.pk,
    )


def new_events(user, before):
    return events(user)[len(before):]


def failed_sign_ins(user):
    """Failed password attempts are ledgered under the attempted username, not the staff ID."""
    return query("SELECT COUNT(*) FROM audit.AuditEvent WHERE EventType = 'SignInFailed' AND Username = %s",
                 user.username)[0][0]


def fresh(user):
    return StaffUser.objects.using("deploy").get(pk=user.pk)


def make_user(role, password, **fields):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"reset_test_{secrets.token_hex(8)}", role_code=role, password=password,
        first_name="Synthetic", last_name="Reset", **fields,
    )


class Browser:
    """A client that keeps every URL it touches for the privacy check."""

    def __init__(self, remote_addr="192.0.2.10"):
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost", REMOTE_ADDR=remote_addr)

    def _record(self, url, response):
        visited.append(url)
        if response.has_header("Location"):
            visited.append(response["Location"])
        if response.get("Content-Type", "").startswith("text/html"):
            visited.extend(html.unescape(target) for target in
                           re.findall(r'(?:href|action|src)="([^"]*)"', response.content.decode()))
        return response

    nonce = ""

    def get(self, url):
        response = self._record(url, self.client.get(url))
        found = re.search(rb'name="confirmation" value="([^"]+)"', response.content)
        if found:
            self.nonce = found[1].decode()  # what the browser's form would send back
        return response

    def post(self, url, **data):
        if "csrftoken" not in self.client.cookies:
            self.client.get(login)
        data["csrfmiddlewaretoken"] = self.client.cookies["csrftoken"].value
        if url.endswith("/reset-password/"):
            data.setdefault("confirmation", self.nonce)
        return self._record(url, self.client.post(url, data))

    def sign_in(self, username, password):
        self.client.get(login)
        return self.post(login, login=username, password=password)

    def enroll(self, password):
        self.get(enrollment)
        self.post(reverse("account_reauthenticate"), password=password)
        self.get(enrollment)
        self.secret = self.client.session["mfa.totp.secret"]
        return self.post(enrollment, code=self.code())

    def code(self):
        return format_hotp_value(hotp_value(self.secret, int(time.time()) // 30))


def signed_in_browser(role, **fields):
    """A user with a real password, signed in and enrolled with an authenticator."""
    password = secrets.token_urlsafe(24)
    user = make_user(role, password, **fields)
    browser = Browser()
    result = browser.sign_in(user.username, password)
    check(result.status_code == 302 and result.url == enrollment, f"{role} test user must enroll MFA")
    check(browser.enroll(password).status_code == 302, f"{role} enrolls MFA")
    return user, password, browser


def temp_password(response):
    found = re.search(PASSWORD_PATTERN, response.content)
    return found[1].decode() if found else None


def reset_url(user):
    return reverse("staff_admin_reset_password", args=[user.pk])


def confirm_and_reset(admin_browser, target):
    confirmation = admin_browser.get(reset_url(target))
    check(confirmation.status_code == 200, "the confirmation page opens")
    return admin_browser.post(reset_url(target))


def fail_after_audit(execute, sql, params, many, context):
    if "EXEC audit.usp_LogSecurityEvent" in sql:
        sql += " THROW 50006, 'Synthetic audit failure.', 1;"
    return execute(sql, params, many, context)


# Fixtures ----------------------------------------------------------------------------------------------
admin, admin_password, admin_browser = signed_in_browser(Role.SYSTEM_ADMIN)
check(admin_browser.get(reverse("staff_admin_accounts")).status_code == 200, "the System Admin reaches Accounts")
nurse, nurse_password, nurse_browser = signed_in_browser(Role.NURSE)
check(nurse_browser.get(search).status_code == 200, "the Nurse is signed in and can search")

# Confirmation page writes nothing; a bare POST is sent back to it --------------------------------------
before_admin = events(admin)
hash_before = fresh(nurse).password
detail = admin_browser.get(reverse("staff_admin_detail", args=[nurse.pk]))
check(reset_url(nurse).encode() in detail.content and b"Reset password" in detail.content,
      "the account page offers Reset password for another active account")
own = admin_browser.get(reverse("staff_admin_detail", args=[admin.pk]))
check(reset_url(admin).encode() not in own.content, "the admin's own account page offers no reset")
bare = admin_browser.post(reset_url(nurse))
check(bare.status_code == 302 and bare.url == reverse("staff_admin_detail", args=[nurse.pk])
      and fresh(nurse).password == hash_before and events(admin) == before_admin,
      "a reset POST with no confirmation is sent back to the account page and changes nothing")
page = admin_browser.get(reset_url(nurse))
check(page.status_code == 200 and b"shown once" in page.content and b"doesn\xe2\x80\x99t unlock the account" in page.content
      and b"Cancel" in page.content and b"no-referrer" not in page.content
      and b'<meta name="referrer" content="same-origin">' in page.content and "no-store" in page["Cache-Control"]
      and events(admin) == before_admin and fresh(nurse).password == hash_before,
      "the confirmation page explains the reset, uses a same-origin referrer policy and writes nothing")
check(admin_browser.client.post(reset_url(nurse)).status_code == 403, "a reset POST without a CSRF token is refused")
check(fresh(nurse).password == hash_before and events(admin) == before_admin, "a refused POST changes nothing")

# Audit failure keeps the old password ---------------------------------------------------------------------
with connections["default"].execute_wrapper(fail_after_audit):
    failed = admin_browser.post(reset_url(nurse))
check(failed.status_code == 503 and temp_password(failed) is None and b"Synthetic audit failure" not in failed.content
      and fresh(nurse).password == hash_before and not fresh(nurse).must_change_password
      and not any(row[0] == "PasswordReset" for row in events(admin)),
      "an audit failure returns 503, keeps the old password and writes no reset row")

# The reset itself ------------------------------------------------------------------------------------------
admin_browser.get(reset_url(nurse))
result = admin_browser.post(reset_url(nurse))
issued = temp_password(result)
logged = [row for row in events(admin) if row[0] == "PasswordReset"]
nurse_row = fresh(nurse)
check(result.status_code == 200 and issued is not None and "no-store" in result["Cache-Control"]
      and not result.has_header("Location") and b"Password reset." in result.content,
      "a confirmed POST shows one readable temporary password in a private response")
deadline = nurse_row.temporary_password_issued_at + timedelta(hours=24)
check(nurse_row.temporary_password_issued_at is not None
      and f"Expires {deadline:%m/%d/%Y %-I:%M %p} UTC.".encode() in result.content,
      "the hand-off page shows the 24-hour deadline that the database recorded")
check(nurse_row.check_password(issued) and not nurse_row.check_password(nurse_password) and nurse_row.must_change_password
      and nurse_row.password != hash_before and issued not in nurse_row.password,
      "the database holds only the new hash, the old password is dead and the first-change flag is set")
check(logged == [("PasswordReset", "Success", "StaffUser", nurse.pk, None, None)],
      "exactly one PasswordReset row names the admin and the account, with no Detail")
check(not any(issued in str(row) for row in query("SELECT * FROM audit.AuditEvent WHERE StaffUserId = %s", admin.pk)),
      "no ledger row holds the password")
admin_browser.get(reset_url(nurse))
repeat = admin_browser.post(reset_url(nurse))
check(repeat.status_code == 200 and temp_password(repeat) not in (None, issued)
      and fresh(nurse).check_password(temp_password(repeat)) and not fresh(nurse).check_password(issued)
      and len([row for row in events(admin) if row[0] == "PasswordReset"]) == 2,
      "a deliberate second reset issues a new password and replaces the first, with its own row")
issued = temp_password(repeat)

# A stale confirmation (double click, second tab) cannot replace the issued password ------------------------
StaffResetConfirmation.objects.using("deploy").update_or_create(
    admin_id=admin.pk, target_id=nurse.pk,
    defaults={"nonce": "n" * 24, "fingerprint": "0" * 64, "issued_at": timezone.now()},
)
conflict = admin_browser.post(reset_url(nurse), confirmation="n" * 24)
check(conflict.status_code == 302 and conflict.url == reverse("staff_admin_detail", args=[nurse.pk])
      and fresh(nurse).check_password(issued) and len([r for r in events(admin) if r[0] == "PasswordReset"]) == 2,
      "a confirmation made for an earlier password hash is refused and changes nothing")
check(admin_browser.post(reset_url(nurse)).status_code == 302
      and fresh(nurse).check_password(issued), "a POST without a current confirmation is sent back to it")

# An older confirmation page cannot spend a newer one -------------------------------------------------------
admin_browser.get(reset_url(nurse))
older = admin_browser.nonce
admin_browser.get(reset_url(nurse))
newer = admin_browser.nonce
before_rows = len([r for r in events(admin) if r[0] == "PasswordReset"])
refused_old = admin_browser.post(reset_url(nurse), confirmation=older)
check(older != newer and refused_old.status_code == 302 and refused_old.url == reverse("staff_admin_detail", args=[nurse.pk])
      and fresh(nurse).check_password(issued) and len([r for r in events(admin) if r[0] == "PasswordReset"]) == before_rows
      and StaffResetConfirmation.objects.using("deploy").get(admin_id=admin.pk, target_id=nurse.pk).nonce == newer,
      "submitting the older of two confirmation pages is refused and leaves the newer one usable")
# A page for one account can't spend or displace another account's confirmation.
spare = make_user(Role.NURSE, secrets.token_urlsafe(24))
admin_browser.get(reset_url(spare))
spare_nonce = admin_browser.nonce
cross = admin_browser.post(reset_url(nurse), confirmation=spare_nonce)
rows = {row.target_id: row.nonce for row in StaffResetConfirmation.objects.using("deploy").filter(admin_id=admin.pk)}
check(cross.status_code == 302 and rows.get(nurse.pk) == newer and rows.get(spare.pk) == spare_nonce
      and fresh(nurse).check_password(issued),
      "another account's nonce is refused and both accounts' confirmations survive")
used_new = admin_browser.post(reset_url(nurse), confirmation=newer)
issued = temp_password(used_new)
check(used_new.status_code == 200 and issued is not None and fresh(nurse).check_password(issued),
      "the newer confirmation page then works once")

# Old session, old password, temporary password, authenticator ------------------------------------------------
dropped = nurse_browser.get(search)
check(dropped.status_code == 302 and dropped.url.startswith(login),
      "the staff member's open session ends on its next request")
old = Browser()
refused = old.sign_in(nurse.username, nurse_password)
check(refused.status_code == 200 and "_auth_user_id" not in old.client.session, "the old password no longer signs in")
new = Browser()
step = new.sign_in(nurse.username, issued)
check(step.status_code == 302 and step.url == reverse("mfa_authenticate"),
      "the temporary password still goes through the authenticator challenge")
recovery = Authenticator.objects.get(user=nurse, type=Authenticator.Type.RECOVERY_CODES)
done = new.post(reverse("mfa_authenticate"), code=recovery.wrap().get_unused_codes()[0])
check(done.status_code == 302 and new.get(search).url == change and new.get(enrollment).url == change,
      "after the code the only page open is Change password")
chosen = secrets.token_urlsafe(24)
changed = new.post(change, oldpassword=issued, password1=chosen, password2=chosen)
check(changed.status_code == 302 and fresh(nurse).check_password(chosen) and not fresh(nurse).must_change_password
      and new.get(search).status_code == 200, "choosing a new password ends the requirement and opens the app")
check([row for row in events(nurse) if row[0] == "AccountChanged"] == [
    ("AccountChanged", "Success", "StaffPassword", nurse.pk, None, None)],
      "the staff member's change adds one AccountChanged / StaffPassword row")
late = Browser()
check(late.sign_in(nurse.username, issued).status_code == 200, "the temporary password stops working once changed")

# The 24-hour deadline, and a sign-in that a reset interrupts ---------------------------------------------------
def shift_issue_time(user, ago):
    """Move the recorded issue time back so the real clock is `ago` past it."""
    StaffUser.objects.using("deploy").filter(pk=user.pk).update(temporary_password_issued_at=timezone.now() - ago)


def error_text(response):
    return " ".join(re.findall(r'class="errorlist[^"]*"[^>]*>(.*?)</ul>', response.content.decode(), re.S))


def wrong_password_response(user):
    return Browser().sign_in(user.username, secrets.token_urlsafe(24))


def reset_again(user):
    admin_browser.get(reset_url(user))
    return temp_password(admin_browser.post(reset_url(user)))


def next_recovery_code(user):
    return Authenticator.objects.get(user=user, type=Authenticator.Type.RECOVERY_CODES).wrap().get_unused_codes()[0]


first_temp = reset_again(nurse)
shift_issue_time(nurse, timedelta(hours=23, minutes=59))
pending = Browser()
step = pending.sign_in(nurse.username, first_temp)
check(step.status_code == 302 and step.url == reverse("mfa_authenticate"),
      "an enrolled account's reset password still works at 23 h 59 min, up to the authenticator step")
before = events(nurse)
second_temp = reset_again(nurse)
spare_code = next_recovery_code(nurse)
interrupted = pending.post(reverse("mfa_authenticate"), code=spare_code)
check(spare_code in Authenticator.objects.get(user=nurse, type=Authenticator.Type.RECOVERY_CODES)
      .wrap().get_unused_codes(), "the refused sign-in did not use up the recovery code that was submitted")
check(interrupted.status_code == 302 and interrupted.url == login and "_auth_user_id" not in pending.client.session
      and [row[:2] for row in new_events(nurse, before)] == [("SignInFailed", "Denied")]
      and fresh(nurse).check_password(second_temp),
      "a reset between the password step and the authenticator code ends that sign-in")
shift_issue_time(nurse, timedelta(hours=24, minutes=1))
failed_before = failed_sign_ins(nurse)
expired = Browser().sign_in(nurse.username, second_temp)
failed_after_expired = failed_sign_ins(nurse)
wrong = wrong_password_response(nurse)
check(expired.status_code == 200 and expired.status_code == wrong.status_code and error_text(expired)
      and error_text(expired) == error_text(wrong)
      and failed_after_expired == failed_before + 1 and failed_sign_ins(nurse) == failed_before + 2,
      "an expired reset password is refused with the wrong-password message and ledgered like a wrong one")
shift_issue_time(nurse, timedelta(hours=23, minutes=59))
nearly = Browser().sign_in(nurse.username, second_temp)
check(nearly.status_code == 302 and nearly.url == reverse("mfa_authenticate"),
      "the same password worked again once its deadline was moved out: only the clock decided")

timed_plain = make_user(Role.FRONT_DESK, secrets.token_urlsafe(24), last_login=timezone.now() - timedelta(days=3))
timed_temp = reset_again(timed_plain)
shift_issue_time(timed_plain, timedelta(hours=24, minutes=1))
late_plain = Browser().sign_in(timed_plain.username, timed_temp)
wrong = wrong_password_response(timed_plain)
check(late_plain.status_code == 200 and error_text(late_plain) == error_text(wrong) and error_text(late_plain)
      and fresh(timed_plain).last_login is None,
      "an account without an authenticator refuses an expired reset password the same way")
shift_issue_time(timed_plain, timedelta(hours=23, minutes=59))
early_plain = Browser().sign_in(timed_plain.username, timed_temp)
check(early_plain.status_code == 302 and early_plain.url == change,
      "and accepts it at 23 h 59 min, then holds the session at Change password")
create_url = reverse("staff_admin_create")
admin_browser.get(create_url)
untimed_name = f"untimed_{secrets.token_hex(6)}"
made = admin_browser.post(create_url, username=untimed_name, role_code=Role.BILLING,
                          first_name="Synthetic", last_name="Untimed")
untimed = StaffUser.objects.using("deploy").get(username=untimed_name)
check(made.status_code == 200 and temp_password(made) is None and b"Expires" not in made.content
      and untimed.temporary_password_issued_at is None and untimed.must_change_password,
      "an account-creation password has no deadline and its hand-off page shows none")

# No authenticator: the temporary password works once -----------------------------------------------------------
plain_password = secrets.token_urlsafe(24)
plain = make_user(Role.FRONT_DESK, plain_password, last_login=timezone.now() - timedelta(days=3))
admin_browser.get(reset_url(plain))
plain_result = admin_browser.post(reset_url(plain))
plain_temp = temp_password(plain_result)
check(plain_temp is not None and fresh(plain).last_login is None and fresh(plain).must_change_password,
      "resetting an account without an authenticator restores the first-sign-in rule")
first = Browser()
step = first.sign_in(plain.username, plain_temp)
check(step.status_code == 302 and step.url == change and first.get(search).url == change,
      "the temporary password signs in once and holds the session at Change password")
second = Browser()
again = second.sign_in(plain.username, plain_temp)
check(again.status_code == 302 and again.url == login and "_auth_user_id" not in second.client.session
      and events(plain)[-1][:2] == ("SignInFailed", "Denied"),
      "a second use of the temporary password before the change is refused and ledgered")

# Lockout rules are unchanged ------------------------------------------------------------------------------------
locked_password = secrets.token_urlsafe(24)
locked = make_user(Role.BILLING, locked_password, last_login=timezone.now() - timedelta(days=3))
attacker = Browser(remote_addr="192.0.2.55")
attacker.client.get(login)
for _ in range(5):
    last = attacker.post(login, login=locked.username, password=secrets.token_urlsafe(24))
check(last.status_code == 429 and StaffLockoutWindow.objects.using("deploy").filter(username=locked.username).exists(),
      "five wrong passwords lock the account")
admin_browser.get(reset_url(locked))
locked_temp = temp_password(admin_browser.post(reset_url(locked)))
still = Browser(remote_addr="192.0.2.56")
check(locked_temp is not None and still.sign_in(locked.username, locked_temp).status_code == 429,
      "a reset does not clear the lockout")
check(admin_browser.get(reverse("staff_admin_unlock", args=[locked.pk])).status_code == 200
      and admin_browser.post(reverse("staff_admin_unlock", args=[locked.pk])).status_code == 302,
      "Unlock account is still its own confirmed action")
open_again = Browser(remote_addr="192.0.2.57")
check(open_again.sign_in(locked.username, locked_temp).url == change,
      "after the unlock the temporary password signs in and is held at Change password")

# Refusals --------------------------------------------------------------------------------------------------------
before = events(admin)
own_confirm = admin_browser.get(reset_url(admin))
check(own_confirm.status_code == 302 and own_confirm.url == reverse("staff_admin_detail", args=[admin.pk])
      and events(admin) == before, "the admin can't reset their own password and nothing is written")
own_hash = fresh(admin).password
own_post = admin_browser.post(reset_url(admin))
check(own_post.status_code == 302 and fresh(admin).password == own_hash and events(admin) == before,
      "a forced POST for the admin's own account changes nothing")
disabled = make_user(Role.NURSE, secrets.token_urlsafe(24), is_active=False)
off = admin_browser.get(reset_url(disabled))
check(off.status_code == 302 and off.url == reverse("staff_admin_detail", args=[disabled.pk]),
      "a disabled account can't be reset")
check(admin_browser.get(reverse("staff_admin_reset_password", args=[2_000_000_000])).status_code == 404,
      "an unknown account is not found")

for role in (Role.BILLING, Role.PROVIDER):
    other, other_password, other_browser = signed_in_browser(role)
    target_hash = fresh(plain).password
    before = events(other)
    other_browser.get(search)
    got = other_browser.get(reset_url(plain))
    posted = other_browser.post(reset_url(plain))
    check(got.status_code == 403 and posted.status_code == 403 and temp_password(posted) is None
          and events(other)[len(before):] == [("AccessDenied", "Denied", "StaffAdmin", None, None, None)] * 2
          and fresh(plain).password == target_hash,
          f"{role} is refused twice with patient-free ledger rows and changes nothing")

# Reports and hygiene --------------------------------------------------------------------------------------------
manager, manager_password, manager_browser = signed_in_browser(Role.PRACTICE_MANAGER)
shown = manager_browser.post(reverse("reports:security_events"), action="run", event_type="PasswordReset")
check(shown.status_code == 200 and admin.username.encode() in shown.content and b"Password reset" in shown.content
      and not re.search(PASSWORD_PATTERN, shown.content),
      "the Practice Manager sees the reset on Security events without any password")
check(all(row[5] is None for row in events(admin) if row[0] == "PasswordReset"),
      "reset rows carry no Detail")
words = re.compile(r"[a-z]+-[a-z]+-[a-z]+-[a-z]+-\d\d")
decoded = [unquote_plus(url) for url in visited]
check(decoded and not any(words.search(url) for url in decoded)
      and not any(secret in url for url in decoded for secret in (issued, plain_temp, locked_temp)),
      f"no temporary password appears in any of {len(visited)} visited, link or form URLs")
