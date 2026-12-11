"""Exercise the real allauth views with SQLite and an injectable audit writer."""
import os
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

from allauth.mfa.models import Authenticator  # noqa: E402
from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from axes.handlers.proxy import AxesProxyHandler  # noqa: E402
from django.contrib.auth import SESSION_KEY  # noqa: E402
from django.contrib.sessions.models import Session  # noqa: E402
from django.core.cache import cache  # noqa: E402
from django.db import DatabaseError, connection  # noqa: E402
from django.test import Client, TransactionTestCase, override_settings  # noqa: E402
from django.test.runner import DiscoverRunner  # noqa: E402
from django.urls import reverse  # noqa: E402

from accounts.audit import SESSION_TOTP_ID  # noqa: E402
from accounts.models import Role, StaffLockoutWindow, StaffUser  # noqa: E402


class AuthAuditTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.password = secrets.token_urlsafe(24)
        self.user = StaffUser.objects.create_user("synthetic_nurse", self.password, role_code=Role.NURSE)
        self.failing_events = set()
        self.attempted_events = []

        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE test_auth_audit (event varchar(24) NOT NULL)")
        self.addCleanup(self.remove_audit_table)
        self.enterContext(patch("accounts.audit.record_security_event", side_effect=self.write_audit))
        self.enterContext(patch("accounts.adapter.record_security_event", side_effect=self.write_audit))

    def remove_audit_table(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE test_auth_audit")

    def write_audit(self, request, event, outcome, *, user=None, username=None, object_type=None, object_id=None):
        self.attempted_events.append(event)
        if event == "MfaEnrolled":
            self.assertTrue(connection.in_atomic_block)
            self.assertIsNone(request.session.get(SESSION_TOTP_ID))
            self.assertCountEqual(
                Authenticator.objects.filter(user=self.user).values_list("type", flat=True),
                ["totp", "recovery_codes"],
            )

        # For success transitions, a simulated failure after writing also tests audit rollback.
        if event not in self.failing_events or connection.in_atomic_block:
            with connection.cursor() as cursor:
                cursor.execute("INSERT INTO test_auth_audit (event) VALUES (%s)", [event])
        if event in self.failing_events:
            raise DatabaseError("synthetic private driver diagnostics")

    def event_count(self, event):
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM test_auth_audit WHERE event = %s", [event])
            return cursor.fetchone()[0]

    def password_login(self, password):
        return self.client.post(reverse("account_login"), {"login": self.user.username, "password": password})

    def start_enrollment(self):
        self.assertRedirects(
            self.password_login(self.password), reverse("mfa_activate_totp"), fetch_redirect_response=False
        )
        response = self.client.get(reverse("mfa_activate_totp"))
        self.assertTrue(response.url.startswith(reverse("account_reauthenticate")))
        self.client.post(reverse("account_reauthenticate"), {"password": self.password})
        self.assertEqual(self.client.get(reverse("mfa_activate_totp")).status_code, 200)
        return self.client.session["mfa.totp.secret"]

    def post_totp(self, view, seed):
        current_code = format_hotp_value(hotp_value(seed, int(time.time()) // 30))
        return self.client.post(reverse(view), {"code": current_code})

    def start_mfa_login(self):
        seed = self.start_enrollment()
        self.assertEqual(self.post_totp("mfa_activate_totp", seed).status_code, 302)
        self.client.post(reverse("account_logout"))
        response = self.password_login(self.password)
        self.assertRedirects(response, reverse("mfa_authenticate"), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
        return seed

    def assert_unavailable(self, response):
        self.assertContains(response, "Authentication is temporarily unavailable.", status_code=503)
        self.assertNotContains(response, "synthetic private driver diagnostics", status_code=503)

    def test_enrollment_audit_failure_rolls_back_both_factors(self):
        seed = self.start_enrollment()
        self.failing_events.add("MfaEnrolled")
        with self.assertLogs("accounts.audit", level="ERROR"):
            self.assert_unavailable(self.post_totp("mfa_activate_totp", seed))
        self.assertFalse(Authenticator.objects.filter(user=self.user).exists())
        self.assertEqual(self.event_count("MfaEnrolled"), 0)
        self.assertIsNone(self.client.session.get(SESSION_TOTP_ID))
        self.assertRedirects(
            self.client.get(reverse("mfa_index")), reverse("mfa_activate_totp"), fetch_redirect_response=False
        )

        self.failing_events.clear()
        self.assertEqual(self.post_totp("mfa_activate_totp", seed).status_code, 302)
        totp = Authenticator.objects.get(user=self.user, type=Authenticator.Type.TOTP)
        self.assertEqual(self.client.session[SESSION_TOTP_ID], totp.pk)
        self.assertEqual(self.event_count("MfaEnrolled"), 1)

    def test_sign_in_audit_failure_preserves_recovery_code(self):
        self.start_mfa_login()
        recovery = Authenticator.objects.get(user=self.user, type=Authenticator.Type.RECOVERY_CODES)
        code = recovery.wrap().get_unused_codes()[0]
        self.failing_events.add("SignIn")
        with self.assertLogs("accounts.audit", level="ERROR"):
            self.assert_unavailable(self.client.post(reverse("mfa_authenticate"), {"code": code}))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertNotIn(SESSION_TOTP_ID, self.client.session)
        self.assertIn(code, Authenticator.objects.get(pk=recovery.pk).wrap().get_unused_codes())
        self.assertEqual(self.event_count("SignIn"), 1)  # The initial enrollment session.

        self.failing_events.clear()
        self.assertEqual(self.client.post(reverse("mfa_authenticate"), {"code": code}).status_code, 302)
        self.assertIn(SESSION_KEY, self.client.session)
        self.assertNotIn(code, Authenticator.objects.get(pk=recovery.pk).wrap().get_unused_codes())
        self.assertEqual(self.event_count("SignIn"), 2)

    def test_totp_sign_in_still_succeeds(self):
        seed = self.start_mfa_login()
        self.assertEqual(self.post_totp("mfa_authenticate", seed).status_code, 302)
        self.assertIn(SESSION_KEY, self.client.session)
        self.assertEqual(self.event_count("SignIn"), 2)

    def test_disabled_staff_session_stays_revoked_after_reactivation(self):
        seed = self.start_mfa_login()
        self.assertEqual(self.post_totp("mfa_authenticate", seed).status_code, 302)
        protected_url = reverse("patients:search")
        self.assertEqual(self.client.get(protected_url).status_code, 200)

        session_key = self.client.session.session_key
        sign_outs = self.event_count("SignOut")
        StaffUser.objects.filter(pk=self.user.pk).update(is_active=False)
        denied = self.client.get(protected_url)
        self.assertEqual(denied.status_code, 302)
        self.assertTrue(denied.url.startswith(reverse("account_login")))
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())
        self.assertEqual(self.event_count("SignOut"), sign_outs + 1)

        StaffUser.objects.filter(pk=self.user.pk).update(is_active=True)
        replay = Client()
        replay.cookies[settings.SESSION_COOKIE_NAME] = session_key
        denied = replay.get(protected_url)
        self.assertEqual(denied.status_code, 302)
        self.assertTrue(denied.url.startswith(reverse("account_login")))
        self.assertNotIn(SESSION_KEY, replay.session)

    def test_failed_mfa_audit_leaves_sign_in_incomplete(self):
        self.start_mfa_login()
        self.failing_events.add("SignInFailed")
        with self.assertLogs("accounts.audit", level="ERROR"):
            self.assert_unavailable(self.client.post(reverse("mfa_authenticate"), {"code": "invalid"}))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(self.event_count("SignInFailed"), 0)

    def test_first_password_sign_in_requires_audit(self):
        self.failing_events.add("SignIn")
        with self.assertLogs("accounts.audit", level="ERROR"):
            self.assert_unavailable(self.password_login(self.password))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(self.event_count("SignIn"), 0)

    @override_settings(AXES_FAILURE_LIMIT=5)
    def test_audit_failures_preserve_axes_counting_and_lockout_response(self):
        self.failing_events.update(["SignInFailed", "Lockout"])
        with self.assertLogs("accounts.audit", level="ERROR"):
            for _ in range(4):
                self.assert_unavailable(self.password_login("wrong"))
            self.assertEqual(self.password_login("wrong").status_code, 429)
            self.assertEqual(self.password_login(self.password).status_code, 429)

        self.assertEqual(len(StaffLockoutWindow.objects.get(username=self.user.username).failures), 5)
        self.assertIn("Lockout", self.attempted_events)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_mfa_views_keep_csrf_protection(self):
        client = Client(enforce_csrf_checks=True)
        for view in ("mfa_activate_totp", "mfa_authenticate"):
            self.assertEqual(client.post(reverse(view), {"code": "invalid"}).status_code, 403)

    @override_settings(AXES_FAILURE_LIMIT=5, AXES_COOLOFF_TIME=timedelta(minutes=15))
    def test_only_failures_within_the_last_fifteen_minutes_count(self):
        start = datetime(2026, 12, 2, tzinfo=timezone.utc)
        # Minute zero has expired when the fifth failure arrives at minute 16.
        for minute in (0, 4, 8, 12, 16):
            with self.subTest(minute=minute), patch(
                "axes.handlers.proxy.now", return_value=start + timedelta(minutes=minute)
            ):
                self.assertEqual(self.password_login("wrong").status_code, 200)
        with patch("axes.handlers.proxy.now", return_value=start + timedelta(minutes=17)):
            self.assertEqual(self.password_login("wrong").status_code, 429)

    @override_settings(AXES_FAILURE_LIMIT=5, AXES_COOLOFF_TIME=timedelta(minutes=15))
    def test_account_lockout_spans_addresses_without_extending_on_retry(self):
        start = datetime(2026, 12, 2, tzinfo=timezone.utc)
        with patch("axes.handlers.proxy.now", return_value=start):
            for number in range(1, 6):
                client = Client(REMOTE_ADDR=f"192.0.2.{number}")
                response = client.post(reverse("account_login"), {"login": self.user.username, "password": "invalid"})
                self.assertEqual(response.status_code, 429 if number == 5 else 200)
        with patch("axes.handlers.proxy.now", return_value=start + timedelta(minutes=14)):
            self.assertEqual(self.password_login(self.password).status_code, 429)
        with patch("axes.handlers.proxy.now", return_value=start + timedelta(minutes=15)):
            self.assertEqual(self.password_login(self.password).status_code, 302)
        self.assertFalse(StaffLockoutWindow.objects.filter(username=self.user.username).exists())

    def test_axes_username_reset_removes_the_account_window(self):
        self.password_login("wrong")
        self.assertTrue(StaffLockoutWindow.objects.filter(username=self.user.username).exists())
        AxesProxyHandler.reset_attempts(username="ＳＹＮＴＨＥＴＩＣ＿ＮＵＲＳＥ")
        self.assertFalse(StaffLockoutWindow.objects.filter(username=self.user.username).exists())

    def test_staff_accounts_cannot_send_email(self):
        with self.assertRaisesMessage(NotImplementedError, "Staff accounts have no email address."):
            self.user.email_user("Synthetic subject", "Synthetic body")


if __name__ == "__main__":
    sys.exit(bool(DiscoverRunner(verbosity=2).run_tests([__name__])))
