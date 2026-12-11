"""Exercise the first sign-in temporary password change through the real allauth URLs on SQLite."""
import os
import secrets
import sys
import time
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

from allauth.mfa.models import Authenticator  # noqa: E402
from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.contrib.auth import SESSION_KEY  # noqa: E402
from django.contrib.sessions.models import Session  # noqa: E402
from django.core.cache import cache  # noqa: E402
from django.db import DatabaseError, connection  # noqa: E402
from django.test import Client, TransactionTestCase  # noqa: E402
from django.test.runner import DiscoverRunner  # noqa: E402
from django.urls import reverse  # noqa: E402

from accounts.audit import SESSION_TOTP_ID  # noqa: E402
from accounts.forms import StaffChangePasswordForm  # noqa: E402
from accounts.models import Role, StaffUser  # noqa: E402

CHANGE_URL = reverse("account_change_password")
SIGN_IN_FOR_CHANGE = f"{reverse('account_login')}?next={CHANGE_URL}"
PROTECTED_VIEWS = ("staff_home", "patients:search", "mfa_activate_totp", "mfa_index", "account_reauthenticate")


class FirstSignInPasswordTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.temporary = secrets.token_urlsafe(18)
        self.chosen = secrets.token_urlsafe(18)
        self.user = StaffUser.objects.create_user(
            "synthetic_new_frontdesk", self.temporary, role_code=Role.FRONT_DESK, must_change_password=True
        )
        self.failing_events = set()
        self.audit_calls = []

        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE test_auth_audit (event varchar(24) NOT NULL)")
        self.addCleanup(self.remove_audit_table)
        self.enterContext(patch("accounts.audit.record_security_event", side_effect=self.write_audit))
        self.enterContext(patch("accounts.adapter.record_security_event", side_effect=self.write_audit))

    def remove_audit_table(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE test_auth_audit")

    def write_audit(self, request, event, outcome, *, user=None, username=None, **details):
        self.audit_calls.append((event, outcome, user.pk if user else None, username, details))
        if event == "AccountChanged":
            self.assertTrue(connection.in_atomic_block)
        # Write first so a simulated failure inside the transaction also proves the audit row rolls back.
        if event not in self.failing_events or connection.in_atomic_block:
            with connection.cursor() as cursor:
                cursor.execute("INSERT INTO test_auth_audit (event) VALUES (%s)", [event])
        if event in self.failing_events:
            raise DatabaseError("synthetic private driver diagnostics")

    def event_count(self, event):
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM test_auth_audit WHERE event = %s", [event])
            return cursor.fetchone()[0]

    def password_login(self, password, client=None):
        client = client or self.client
        return client.post(reverse("account_login"), {"login": self.user.username, "password": password})

    def change(self, old, new, again=None, client=None):
        client = client or self.client
        return client.post(CHANGE_URL, {"oldpassword": old, "password1": new, "password2": again or new})

    def sign_in_pending(self):
        response = self.password_login(self.temporary)
        self.assertRedirects(response, CHANGE_URL, fetch_redirect_response=False)
        self.assertIn(SESSION_KEY, self.client.session)

    def post_totp(self, view, seed):
        current_code = format_hotp_value(hotp_value(seed, int(time.time()) // 30))
        return self.client.post(reverse(view), {"code": current_code})

    def enroll_mfa(self, password):
        response = self.client.get(reverse("mfa_activate_totp"))
        self.assertTrue(response.url.startswith(reverse("account_reauthenticate")))
        self.client.post(reverse("account_reauthenticate"), {"password": password})
        self.assertEqual(self.client.get(reverse("mfa_activate_totp")).status_code, 200)
        seed = self.client.session["mfa.totp.secret"]
        self.assertEqual(self.post_totp("mfa_activate_totp", seed).status_code, 302)
        return seed

    def test_account_page_holds_password_and_two_factor(self):
        self.sign_in_pending()
        self.change(self.temporary, self.chosen)
        self.enroll_mfa(self.chosen)

        page = self.client.get(CHANGE_URL)
        self.assertContains(page, 'name="oldpassword"')
        self.assertContains(page, "Two-factor authentication</h2>")
        self.assertContains(page, reverse("mfa_generate_recovery_codes"))
        self.assertNotContains(page, reverse("mfa_deactivate_totp"))

        codes = self.client.get(reverse("mfa_view_recovery_codes"))
        self.assertContains(codes, f'<a class="btn" href="{reverse('staff_home')}">Continue</a>', html=True)
        self.assertNotContains(self.client.get(reverse("mfa_index")), reverse("mfa_deactivate_totp"))

    def assert_pending(self):
        self.user.refresh_from_db()
        self.assertTrue(self.user.must_change_password)
        self.assertTrue(self.user.check_password(self.temporary))
        self.assertEqual(self.event_count("AccountChanged"), 0)

    def assert_no_secrets(self, response, *values):
        for value in values:
            self.assertNotContains(response, value, status_code=response.status_code)
        for call in self.audit_calls:
            for value in values:
                self.assertNotIn(value, repr(call))

    def test_new_account_changes_password_then_enrolls_mfa(self):
        self.sign_in_pending()
        session_key = self.client.session.session_key
        page = self.client.get(CHANGE_URL)
        self.assertContains(page, 'name="oldpassword"')
        self.assertContains(page, "csrfmiddlewaretoken")
        self.assertNotContains(page, reverse("account_reset_password"))
        self.assertNotContains(page, "Two-factor authentication</h2>")

        response = self.change(self.temporary, self.chosen)
        self.assertRedirects(response, reverse("mfa_activate_totp"), fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertFalse(self.user.must_change_password)
        self.assertTrue(self.user.check_password(self.chosen))
        self.assertFalse(self.user.check_password(self.temporary))
        self.assertTrue(self.user.password.startswith("pbkdf2_sha256$"))
        self.assertNotIn(self.chosen, self.user.password)

        self.assertEqual(self.event_count("AccountChanged"), 1)
        changed = [call for call in self.audit_calls if call[0] == "AccountChanged"]
        self.assertEqual(
            changed,
            [("AccountChanged", "Success", self.user.pk, None,
              {"object_type": "StaffPassword", "object_id": self.user.pk})],
        )
        self.assert_no_secrets(response, self.temporary, self.chosen)

        # The session survives under a new key; the pre-change key is gone.
        self.assertIn(SESSION_KEY, self.client.session)
        self.assertNotEqual(self.client.session.session_key, session_key)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())

        # MFA enrollment is still required before clinical pages.
        for view in ("staff_home", "patients:search", "mfa_index"):
            with self.subTest(view=view):
                self.assertRedirects(
                    self.client.get(reverse(view)), reverse("mfa_activate_totp"), fetch_redirect_response=False
                )
        self.enroll_mfa(self.chosen)
        self.assertEqual(self.client.get(reverse("patients:search")).status_code, 200)
        self.assertEqual(self.event_count("MfaEnrolled"), 1)

        # A fresh sign-in uses the new password and asks for MFA.
        self.client.post(reverse("account_logout"))
        self.assertEqual(self.password_login(self.temporary).status_code, 200)
        self.assertRedirects(
            self.password_login(self.chosen), reverse("mfa_authenticate"), fetch_redirect_response=False
        )
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_pending_account_is_held_at_the_change_page(self):
        self.sign_in_pending()
        for view in PROTECTED_VIEWS:
            with self.subTest(view=view):
                response = self.client.get(reverse(view))
                self.assertRedirects(response, CHANGE_URL, fetch_redirect_response=False)
        posted = self.client.post(reverse("patients:search"), {"last_name": "Synthetic"})
        self.assertRedirects(posted, CHANGE_URL, fetch_redirect_response=False)
        reauth = self.client.post(reverse("account_reauthenticate"), {"password": self.temporary})
        self.assertRedirects(reauth, CHANGE_URL, fetch_redirect_response=False)
        self.assertFalse(Authenticator.objects.filter(user=self.user).exists())
        self.assert_pending()

        self.assertRedirects(
            self.client.post(reverse("account_logout")), reverse("account_login"), fetch_redirect_response=False
        )
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(self.event_count("SignOut"), 1)
        self.assertRedirects(
            self.client.get(CHANGE_URL), SIGN_IN_FOR_CHANGE,
            fetch_redirect_response=False,
        )

    def test_rejected_submissions_leave_the_temporary_password(self):
        self.sign_in_pending()
        short = "Short1!"
        cases = {
            "wrong temporary": ({"oldpassword": "not-the-temporary", "password1": self.chosen,
                                 "password2": self.chosen}, "oldpassword"),
            "same password": ({"oldpassword": self.temporary, "password1": self.temporary,
                               "password2": self.temporary}, "password1"),
            "mismatch": ({"oldpassword": self.temporary, "password1": self.chosen,
                          "password2": self.chosen + "x"}, "password2"),
            "too short": ({"oldpassword": self.temporary, "password1": short, "password2": short}, "password1"),
        }
        for name, (data, field) in cases.items():
            with self.subTest(name):
                cache.clear()  # allauth limits password changes to five a minute.
                response = self.client.post(CHANGE_URL, data)
                self.assertEqual(response.status_code, 200)
                self.assertIn(field, response.context["form"].errors)
                self.assert_no_secrets(response, self.temporary, self.chosen, short)
                self.assert_pending()

        cache.clear()
        for data in ({}, {"oldpassword": self.temporary}, {"password1": self.chosen, "password2": self.chosen}):
            with self.subTest(data=sorted(data)):
                response = self.client.post(CHANGE_URL, data)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)
                self.assert_pending()

        cache.clear()
        common_password = self.change(self.temporary, "qwerty123456")
        self.assertIn("password1", common_password.context["form"].errors)
        self.assert_pending()
        self.assertRedirects(self.client.get(reverse("patients:search")), CHANGE_URL, fetch_redirect_response=False)

    def test_change_keeps_csrf_protection(self):
        client = Client(enforce_csrf_checks=True)
        login = client.get(reverse("account_login"))
        token = login.cookies[settings.CSRF_COOKIE_NAME].value
        client.post(
            reverse("account_login"),
            {"login": self.user.username, "password": self.temporary, "csrfmiddlewaretoken": token},
        )
        self.assertIn(SESSION_KEY, client.session)
        self.assertEqual(self.change(self.temporary, self.chosen, client=client).status_code, 403)
        self.assert_pending()

    def test_anonymous_and_disabled_actors_cannot_change(self):
        response = self.change(self.temporary, self.chosen)
        self.assertRedirects(
            response, SIGN_IN_FOR_CHANGE, fetch_redirect_response=False
        )
        self.assert_pending()

        self.sign_in_pending()
        StaffUser.objects.filter(pk=self.user.pk).update(is_active=False)
        response = self.change(self.temporary, self.chosen)
        self.assertTrue(response.url.startswith(reverse("account_login")))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assert_pending()

    def test_disable_during_change_is_not_overwritten(self):
        self.sign_in_pending()
        clean = StaffChangePasswordForm.clean

        def disable_then_clean(form):
            StaffUser.objects.filter(pk=self.user.pk).update(is_active=False)
            return clean(form)

        with patch.object(StaffChangePasswordForm, "clean", disable_then_clean):
            response = self.change(self.temporary, self.chosen)
        self.assertRedirects(response, reverse("account_login"), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)
        self.assert_pending()

    def test_audit_failure_rolls_back_the_change(self):
        self.sign_in_pending()
        session_key = self.client.session.session_key
        self.failing_events.add("AccountChanged")
        with self.assertLogs("accounts.audit", level="ERROR"):
            response = self.change(self.temporary, self.chosen)
        self.assertContains(response, "Authentication is temporarily unavailable.", status_code=503)
        self.assertNotContains(response, "synthetic private driver diagnostics", status_code=503)
        self.assert_no_secrets(response, self.temporary, self.chosen)
        self.assert_pending()
        self.assertEqual(self.client.session.session_key, session_key)
        self.assertRedirects(self.client.get(reverse("patients:search")), CHANGE_URL, fetch_redirect_response=False)

        self.failing_events.clear()
        self.assertRedirects(
            self.change(self.temporary, self.chosen), reverse("mfa_activate_totp"), fetch_redirect_response=False
        )
        self.assertEqual(self.event_count("AccountChanged"), 1)

    def test_temporary_password_cannot_start_a_second_session(self):
        other = Client()
        self.sign_in_pending()
        self.assertRedirects(
            self.password_login(self.temporary, client=other), reverse("account_login"),
            fetch_redirect_response=False,
        )
        self.assertNotIn(SESSION_KEY, other.session)
        self.assertEqual(self.client.get(CHANGE_URL).status_code, 200)

    def test_failed_sign_in_audit_does_not_consume_temporary_password(self):
        self.failing_events.add("SignIn")
        with self.assertLogs("accounts.audit", level="ERROR"):
            response = self.password_login(self.temporary)
        self.assertEqual(response.status_code, 503)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.last_login)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.failing_events.clear()
        self.sign_in_pending()

    def test_change_ends_other_existing_sessions(self):
        self.sign_in_pending()
        other = Client()
        other.force_login(self.user)
        self.assertIn(SESSION_KEY, other.session)
        self.change(self.temporary, self.chosen)
        response = other.get(CHANGE_URL)
        self.assertTrue(response.url.startswith(reverse("account_login")))
        self.assertNotIn(SESSION_KEY, other.session)

    def test_enrolled_account_with_pending_change_still_needs_mfa(self):
        StaffUser.objects.filter(pk=self.user.pk).update(must_change_password=False)
        self.client.post(reverse("account_login"), {"login": self.user.username, "password": self.temporary})
        seed = self.enroll_mfa(self.temporary)
        self.client.post(reverse("account_logout"))
        StaffUser.objects.filter(pk=self.user.pk).update(must_change_password=True)
        authenticators = list(Authenticator.objects.filter(user=self.user).values_list("pk", "data"))

        # The password alone reaches the MFA challenge, not the change page.
        self.assertRedirects(
            self.password_login(self.temporary), reverse("mfa_authenticate"), fetch_redirect_response=False
        )
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertRedirects(
            self.client.get(CHANGE_URL), SIGN_IN_FOR_CHANGE,
            fetch_redirect_response=False,
        )
        self.assertRedirects(
            self.change(self.temporary, self.chosen), SIGN_IN_FOR_CHANGE,
            fetch_redirect_response=False,
        )
        self.assert_pending()

        self.assertRedirects(self.post_totp("mfa_authenticate", seed), CHANGE_URL, fetch_redirect_response=False)
        verified_id = self.client.session[SESSION_TOTP_ID]
        self.assertIsNotNone(verified_id)
        self.assertRedirects(self.client.get(reverse("patients:search")), CHANGE_URL, fetch_redirect_response=False)

        self.assertRedirects(
            self.change(self.temporary, self.chosen), reverse("staff_home"), fetch_redirect_response=False
        )
        self.assertEqual(self.client.session[SESSION_TOTP_ID], verified_id)
        self.assertEqual(self.client.get(reverse("patients:search")).status_code, 200)
        self.assertEqual(
            list(Authenticator.objects.filter(user=self.user).values_list("pk", "data")), authenticators
        )
        self.user.refresh_from_db()
        self.assertFalse(self.user.must_change_password)

        self.client.post(reverse("account_logout"))
        self.assertRedirects(
            self.password_login(self.chosen), reverse("mfa_authenticate"), fetch_redirect_response=False
        )
        self.assertNotIn(SESSION_KEY, self.client.session)
        search = reverse("patients:search")
        self.assertRedirects(
            self.client.get(search), f"{reverse('account_login')}?next={search}", fetch_redirect_response=False
        )

    def test_unflagged_change_is_also_audited(self):
        StaffUser.objects.filter(pk=self.user.pk).update(must_change_password=False)
        self.client.post(reverse("account_login"), {"login": self.user.username, "password": self.temporary})
        # Without MFA the change page is not reachable.
        self.assertRedirects(
            self.client.get(CHANGE_URL), reverse("mfa_activate_totp"), fetch_redirect_response=False
        )
        self.enroll_mfa(self.temporary)
        self.assertRedirects(
            self.change(self.temporary, self.chosen), reverse("staff_home"), fetch_redirect_response=False
        )
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.chosen))
        self.assertEqual(self.event_count("AccountChanged"), 1)


if __name__ == "__main__":
    sys.exit(bool(DiscoverRunner(verbosity=2).run_tests([__name__])))
