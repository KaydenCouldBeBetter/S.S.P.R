"""Sign-in with a reset password on SQLite: the 24-hour limit and a sign-in that a reset interrupts (US-05).

Real allauth URLs, the real adapter and backends, a stand-in audit table, and a controllable clock.
Enke might ask what happens at exactly 24 hours. The password is already refused: the deadline is the first
instant it no longer works, and the check says `>=`.
"""
import os
import re
import secrets
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import django  # noqa: E402
from django.conf import settings  # noqa: E402

with patch.dict(os.environ, {"DJANGO_SECRET_KEY": secrets.token_urlsafe(60)}):
    from config.settings import common

settings.configure(
    **{name: value for name, value in vars(common).items() if name.isupper()},
    DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
)
django.setup()

from allauth.core.exceptions import ImmediateHttpResponse  # noqa: E402
from allauth.mfa.models import Authenticator  # noqa: E402
from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.contrib.auth import SESSION_KEY  # noqa: E402
from django.contrib.auth.hashers import make_password  # noqa: E402
from django.core.cache import cache  # noqa: E402
from django.db.models import QuerySet  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import Client, RequestFactory, TransactionTestCase  # noqa: E402
from django.test.runner import DiscoverRunner  # noqa: E402
from django.urls import reverse  # noqa: E402

from accounts import credentials  # noqa: E402
from accounts.adapter import AccountAdapter  # noqa: E402
from accounts.models import Role, StaffLockoutWindow, StaffUser  # noqa: E402

CHANGE_URL = reverse("account_change_password")
LOGIN_URL = reverse("account_login")
MFA_URL = reverse("mfa_authenticate")
ISSUED = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
DAY = timedelta(hours=24)
SECOND = timedelta(seconds=1)


class ResetSignInTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.clock = ISSUED
        self.enterContext(patch.object(credentials, "now", side_effect=lambda: self.clock))
        self.audit_calls = []
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE test_auth_audit (event varchar(24) NOT NULL)")
        self.addCleanup(self.remove_audit_table)
        self.enterContext(patch("accounts.audit.record_security_event", side_effect=self.write_audit))
        self.enterContext(patch("accounts.adapter.record_security_event", side_effect=self.write_audit))
        self.permanent = secrets.token_urlsafe(18)
        self.temporary = "maple-river-quartz-lantern-47"
        self.user = StaffUser.objects.create_user(
            "synthetic_reset_nurse", self.permanent, role_code=Role.NURSE, first_name="Synthetic", last_name="Nurse",
        )

    def remove_audit_table(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE test_auth_audit")

    def write_audit(self, request, event, outcome, *, user=None, username=None, **details):
        self.audit_calls.append((event, outcome, user.pk if user else None, username))
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO test_auth_audit (event) VALUES (%s)", [event])

    def events(self, event):
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM test_auth_audit WHERE event = %s", [event])
            return cursor.fetchone()[0]

    def issue_reset(self, password=None, issued=ISSUED, last_login="unchanged"):
        """What reset_staff_password stores: a new hash, the first-change flag and the issue time."""
        fields = {
            "password": make_password(password or self.temporary), "must_change_password": True,
            "temporary_password_issued_at": issued,
        }
        if last_login != "unchanged":
            fields["last_login"] = last_login
        StaffUser.objects.filter(pk=self.user.pk).update(**fields)

    def sign_in(self, password, client=None):
        client = client or Client()
        return client, client.post(LOGIN_URL, {"login": self.user.username, "password": password})

    def enroll(self):
        """Sign in with the permanent password and enroll an authenticator, as a real user would."""
        client, _ = self.sign_in(self.permanent)
        client.get(reverse("mfa_activate_totp"))
        client.post(reverse("account_reauthenticate"), {"password": self.permanent})
        client.get(reverse("mfa_activate_totp"))
        seed = client.session["mfa.totp.secret"]
        code = format_hotp_value(hotp_value(seed, int(time.time()) // 30))
        self.assertEqual(client.post(reverse("mfa_activate_totp"), {"code": code}).status_code, 302)
        client.post(reverse("account_logout"))
        self.recovery_codes = list(
            Authenticator.objects.get(user=self.user, type=Authenticator.Type.RECOVERY_CODES)
            .wrap().get_unused_codes()
        )

    def next_code(self):
        return self.recovery_codes.pop()

    @staticmethod
    def error_text(response):
        return " ".join(re.findall(r'class="errorlist[^"]*"[^>]*>(.*?)</ul>', response.content.decode(), re.S))

    def assert_refused_like_a_wrong_password(self, response):
        _, wrong = self.sign_in("not-the-password")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.status_code, wrong.status_code)
        self.assertTrue(self.error_text(wrong))
        self.assertEqual(self.error_text(response), self.error_text(wrong))
        self.assertNotIn(SESSION_KEY, response.wsgi_request.session)

    # Without an authenticator -----------------------------------------------------------------------------
    def test_a_reset_password_works_until_the_deadline_and_not_at_it(self):
        self.issue_reset(last_login=None)
        for offset, works in ((-SECOND, True), (timedelta(0), True), (DAY - SECOND, True), (DAY, False),
                              (DAY + SECOND, False), (DAY * 30, False)):
            with self.subTest(offset=offset):
                StaffUser.objects.filter(pk=self.user.pk).update(last_login=None)
                StaffLockoutWindow.objects.all().delete()
                cache.clear()
                self.clock = ISSUED + offset
                client, response = self.sign_in(self.temporary)
                if works:
                    self.assertRedirects(response, CHANGE_URL, fetch_redirect_response=False)
                    self.assertIn(SESSION_KEY, client.session)
                else:
                    self.assert_refused_like_a_wrong_password(response)
                    self.assertNotIn(SESSION_KEY, client.session)
        self.assertEqual(self.events("SignInFailed"), 3 + 3, "Each refusal, and each wrong-password control, is ledgered.")
        self.assertEqual(self.events("SignIn"), 3, "Only the three sign-ins before the deadline are recorded.")

    def test_an_expired_password_counts_toward_the_lockout_like_a_wrong_one(self):
        self.issue_reset(last_login=None)
        self.clock = ISSUED + DAY
        for _ in range(5):
            _, response = self.sign_in(self.temporary)
        self.assertEqual(response.status_code, 429)
        self.clock = ISSUED + SECOND
        _, response = self.sign_in(self.temporary)
        self.assertEqual(response.status_code, 429, "A locked account stays locked until its window ends.")

    def test_the_first_sign_in_path_refuses_a_password_that_expired_after_it_was_checked(self):
        self.issue_reset(last_login=None)
        request = RequestFactory().post(LOGIN_URL)
        request.session = self.client.session
        request.user = StaffUser()
        adapter = AccountAdapter()
        self.clock = ISSUED + DAY - SECOND
        user = adapter.authenticate(request, username=self.user.username, password=self.temporary)
        self.assertIsNotNone(user)
        self.clock = ISSUED + DAY
        with self.assertRaises(ImmediateHttpResponse) as caught:
            adapter.login(request, user)
        self.assertEqual(caught.exception.response.url, LOGIN_URL)
        self.assertEqual(self.events("SignInFailed"), 1)
        self.assertNotIn(SESSION_KEY, request.session)

    def test_a_new_accounts_password_has_no_deadline(self):
        StaffUser.objects.filter(pk=self.user.pk).update(
            password=make_password(self.temporary), must_change_password=True, last_login=None,
        )
        self.clock = ISSUED + DAY * 90
        self.assertIsNone(StaffUser.objects.get(pk=self.user.pk).temporary_password_issued_at)
        _, response = self.sign_in(self.temporary)
        self.assertRedirects(response, CHANGE_URL, fetch_redirect_response=False)

    def test_changing_the_password_clears_the_deadline_and_the_old_temporary_password_is_dead(self):
        self.issue_reset(last_login=None)
        client, response = self.sign_in(self.temporary)
        chosen = secrets.token_urlsafe(18)
        done = client.post(CHANGE_URL, {"oldpassword": self.temporary, "password1": chosen, "password2": chosen})
        self.assertEqual(done.status_code, 302)
        account = StaffUser.objects.get(pk=self.user.pk)
        self.assertIsNone(account.temporary_password_issued_at)
        self.assertFalse(account.must_change_password)
        self.clock = ISSUED + DAY * 3
        self.assertTrue(account.check_password(chosen), "A chosen password never expires.")
        self.assertFalse(account.check_password(self.temporary))

    def test_a_person_already_signed_in_can_still_change_an_expired_temporary_password(self):
        self.issue_reset(last_login=None)
        self.clock = ISSUED + DAY - SECOND
        client, _ = self.sign_in(self.temporary)
        self.clock = ISSUED + DAY + timedelta(minutes=30)
        chosen = secrets.token_urlsafe(18)
        done = client.post(CHANGE_URL, {"oldpassword": self.temporary, "password1": chosen, "password2": chosen})
        self.assertEqual(done.status_code, 302)
        self.assertTrue(StaffUser.objects.get(pk=self.user.pk).check_password(chosen))

    # With an authenticator ----------------------------------------------------------------------------------
    def test_the_deadline_applies_at_the_password_step_for_an_enrolled_account(self):
        self.enroll()
        self.issue_reset()
        self.clock = ISSUED + DAY - SECOND
        client, response = self.sign_in(self.temporary)
        self.assertRedirects(response, MFA_URL, fetch_redirect_response=False)
        done = client.post(MFA_URL, {"code": self.next_code()})
        self.assertRedirects(done, CHANGE_URL, fetch_redirect_response=False)
        self.clock = ISSUED + DAY
        _, response = self.sign_in(self.temporary)
        self.assert_refused_like_a_wrong_password(response)

    def test_a_sign_in_started_before_the_deadline_cannot_finish_after_it(self):
        self.enroll()
        self.issue_reset()
        self.clock = ISSUED + DAY - SECOND
        client, response = self.sign_in(self.temporary)
        self.assertRedirects(response, MFA_URL, fetch_redirect_response=False)
        self.clock = ISSUED + DAY
        before, signed_in = self.events("SignInFailed"), self.events("SignIn")
        done = client.post(MFA_URL, {"code": self.next_code()})
        self.assertRedirects(done, LOGIN_URL, fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, client.session)
        self.assertEqual(self.events("SignInFailed"), before + 1)
        self.assertEqual(self.events("SignIn"), signed_in)

    def lock_then(self, change):
        """Run `change` at the instant the final check takes the account's row lock."""
        original = QuerySet.select_for_update

        def spy(queryset, *args, **kwargs):
            change()
            return original(queryset, *args, **kwargs)

        return patch.object(QuerySet, "select_for_update", spy)

    def test_a_deadline_that_passes_before_the_row_lock_refuses_an_unenrolled_account(self):
        self.issue_reset(last_login=None)
        self.clock = ISSUED + DAY - SECOND
        signed_in = self.events("SignIn")

        def pass_deadline():
            self.clock = ISSUED + DAY

        with self.lock_then(pass_deadline):
            client, response = self.sign_in(self.temporary)
        self.assertRedirects(response, LOGIN_URL, fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, client.session)
        self.assertEqual(self.events("SignIn"), signed_in, "No SignIn / Success for an expired credential.")
        self.assertEqual(self.events("SignInFailed"), 1)

    def test_a_deadline_that_passes_before_the_row_lock_refuses_an_enrolled_account_too(self):
        self.enroll()
        self.issue_reset()
        self.clock = ISSUED + DAY - SECOND
        client, response = self.sign_in(self.temporary)
        self.assertRedirects(response, MFA_URL, fetch_redirect_response=False)
        signed_in, failed = self.events("SignIn"), self.events("SignInFailed")

        def pass_deadline():
            self.clock = ISSUED + DAY

        with self.lock_then(pass_deadline):
            done = client.post(MFA_URL, {"code": self.next_code()})
        self.assertRedirects(done, LOGIN_URL, fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, client.session)
        self.assertEqual((self.events("SignIn"), self.events("SignInFailed")), (signed_in, failed + 1))

    def test_a_credential_replaced_before_the_row_lock_refuses_the_sign_in(self):
        self.issue_reset(last_login=None)
        signed_in = self.events("SignIn")
        replace = lambda: self.issue_reset(password="a-newer-temporary-password-12", last_login=None)  # noqa: E731
        with self.lock_then(replace):
            client, response = self.sign_in(self.temporary)
        self.assertRedirects(response, LOGIN_URL, fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, client.session)
        self.assertEqual(self.events("SignIn"), signed_in)

    def test_a_recovery_code_is_not_spent_by_a_sign_in_that_will_be_refused(self):
        self.enroll()
        code = self.recovery_codes[-1]

        def unused():
            return Authenticator.objects.get(
                user=self.user, type=Authenticator.Type.RECOVERY_CODES).wrap().get_unused_codes()

        def pending():
            self.issue_reset()
            self.clock = ISSUED + DAY - SECOND
            client, response = self.sign_in(self.temporary)
            self.assertRedirects(response, MFA_URL, fetch_redirect_response=False)
            return client

        # Expired after the password step.
        client = pending()
        self.clock = ISSUED + DAY
        done = client.post(MFA_URL, {"code": code})
        self.assertRedirects(done, LOGIN_URL, fetch_redirect_response=False)
        self.assertIn(code, unused(), "An expired credential must not burn a recovery code.")
        StaffLockoutWindow.objects.all().delete()
        # Replaced after the password step.
        client = pending()
        self.issue_reset(password="a-newer-temporary-password-12")
        done = client.post(MFA_URL, {"code": code})
        self.assertRedirects(done, LOGIN_URL, fetch_redirect_response=False)
        self.assertIn(code, unused(), "A replaced credential must not burn a recovery code.")
        self.assertNotIn(SESSION_KEY, client.session)
        # Control: with a valid credential the same code does sign in, and is spent.
        self.clock = ISSUED
        client, response = self.sign_in("a-newer-temporary-password-12")
        done = client.post(MFA_URL, {"code": code})
        self.assertEqual(done.status_code, 302)
        self.assertIn(SESSION_KEY, client.session)
        self.assertNotIn(code, unused())

    # A reset that lands between the password step and the authenticator code ---------------------------------
    def test_an_interrupted_sign_in_finishes_when_nothing_changed(self):
        self.enroll()
        client, response = self.sign_in(self.permanent)
        self.assertRedirects(response, MFA_URL, fetch_redirect_response=False)
        done = client.post(MFA_URL, {"code": self.next_code()})
        self.assertEqual(done.status_code, 302)
        self.assertIn(SESSION_KEY, client.session)

    def test_a_reset_between_the_password_step_and_the_code_refuses_the_sign_in(self):
        self.enroll()
        client, response = self.sign_in(self.permanent)
        self.assertRedirects(response, MFA_URL, fetch_redirect_response=False)
        # The administrator resets the password while the code page is open.
        self.issue_reset()
        before, signed_in = self.events("SignInFailed"), self.events("SignIn")
        done = client.post(MFA_URL, {"code": self.next_code()})
        self.assertRedirects(done, LOGIN_URL, fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, client.session)
        self.assertEqual(self.events("SignInFailed"), before + 1)
        self.assertEqual(self.events("SignIn"), signed_in)
        # A fresh sign-in with the new temporary password still works, and then needs a code.
        _, fresh = self.sign_in(self.temporary)
        self.assertRedirects(fresh, MFA_URL, fetch_redirect_response=False)

    def test_any_password_change_between_the_steps_refuses_the_sign_in(self):
        self.enroll()
        client, _ = self.sign_in(self.permanent)
        account = StaffUser.objects.get(pk=self.user.pk)
        account.set_password(secrets.token_urlsafe(18))
        account.save()
        done = client.post(MFA_URL, {"code": self.next_code()})
        self.assertRedirects(done, LOGIN_URL, fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, client.session)

    def test_a_sign_in_that_never_verified_a_password_is_refused(self):
        request = RequestFactory().post(LOGIN_URL)
        request.session = self.client.session
        request.user = StaffUser()
        with self.assertRaises(ImmediateHttpResponse):
            AccountAdapter().login(request, StaffUser.objects.get(pk=self.user.pk))
        self.assertEqual(self.events("SignIn"), 0)
        self.assertEqual(self.events("SignInFailed"), 1)

    def test_a_password_verified_for_one_account_does_not_complete_another_sign_in(self):
        other = StaffUser.objects.create_user("synthetic_other_nurse", secrets.token_urlsafe(18), role_code=Role.NURSE)
        request = RequestFactory().post(LOGIN_URL)
        request.session = self.client.session
        request.user = StaffUser()
        adapter = AccountAdapter()
        self.assertIsNotNone(adapter.authenticate(request, username=self.user.username, password=self.permanent))
        with self.assertRaises(ImmediateHttpResponse):
            adapter.login(request, other)


if __name__ == "__main__":
    sys.exit(bool(DiscoverRunner(verbosity=2).run_tests([__name__])))
