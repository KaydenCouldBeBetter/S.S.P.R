"""Focused tests for US-03/06: 15-minute idle lock and 12-hour hard session expiry.

Runs against an in-memory SQLite database with mocked audit writes (same pattern as
auth_audit_test.py). No real DB, no network, no push — isolated unit-level coverage.
"""
import os
import secrets
import sys
import time
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import django
from django.conf import settings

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
from django.core.cache import cache  # noqa: E402
from django.db import DatabaseError, connection  # noqa: E402
from django.test import Client, TransactionTestCase, override_settings  # noqa: E402
from django.test.runner import DiscoverRunner  # noqa: E402
from django.urls import reverse  # noqa: E402

from accounts.audit import SESSION_LAST_ACTIVE, SESSION_STARTED_AT, SESSION_TOTP_ID  # noqa: E402
from accounts.models import Role, StaffUser  # noqa: E402


def _totp_code(secret):
    return format_hotp_value(hotp_value(secret, int(time.time()) // 30))


class SessionLockTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.password = secrets.token_urlsafe(24)
        self.user = StaffUser.objects.create_user(
            "lock_nurse", self.password, role_code=Role.NURSE,
            first_name="Lock", last_name="Nurse",
        )
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE test_lock_audit (event varchar(32) NOT NULL)")
        self.addCleanup(self._drop_audit_table)
        self.attempted_events = []
        self.audit_objects = []
        self.enterContext(patch("accounts.audit.record_security_event", side_effect=self._write_audit))
        self.enterContext(patch("accounts.adapter.record_security_event", side_effect=self._write_audit))

    def _drop_audit_table(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE test_lock_audit")

    def _write_audit(self, request, event, outcome, *, user=None, username=None, object_type=None, object_id=None):
        self.attempted_events.append(event)
        self.audit_objects.append((event, object_type))
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO test_lock_audit (event) VALUES (%s)", [event])

    def _enroll_totp(self):
        """Sign in and complete TOTP enrollment. Returns (client, totp_secret)."""
        client = Client()
        client.post(reverse("account_login"), {"login": self.user.username, "password": self.password})
        client.post(reverse("account_reauthenticate"), {"password": self.password})
        response = client.get(reverse("mfa_activate_totp"))
        secret = client.session["mfa.totp.secret"]
        client.post(reverse("mfa_activate_totp"), {"code": _totp_code(secret)})
        return client, secret

    def _full_sign_in(self, secret=None):
        """Return a fully authenticated client (password + TOTP)."""
        client, sec = self._enroll_totp()
        # Sign out then sign back in through the full MFA flow.
        client.post(reverse("account_logout"))
        client.post(reverse("account_login"), {"login": self.user.username, "password": self.password})
        client.post(reverse("mfa_authenticate"), {"code": _totp_code(sec)})
        if secret is not None:
            secret.append(sec)
        return client

    # --- idle lock ---

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_idle_within_limit_allows_access(self):
        client = self._full_sign_in()
        # Simulate last-active 14 minutes ago (under the 15-min limit).
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 840
        session.save()
        response = client.get(reverse("mfa_index"))
        self.assertEqual(response.status_code, 200)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_idle_past_limit_redirects_to_lock_screen(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        response = client.get(reverse("mfa_index"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("session_lock"), response["Location"])
        self.assertIn("?next=", response["Location"])
        # Session is still alive (not logged out).
        self.assertIn(SESSION_KEY, client.session)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_post_to_protected_view_while_idle_redirects_to_lock_screen(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        # POST to a protected view — must not be replayed; redirected to lock screen.
        response = client.post(reverse("patients:search"), {"last_name": "Smith"})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("session_lock"), response["Location"])
        # next= points to the path only (no POST data leaked).
        self.assertEqual(parse_qs(urlsplit(response["Location"]).query), {"next": ["/patients/search/"]})

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_lock_screen_accessible_while_session_locked(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        response = client.get(reverse("session_lock") + "?next=/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Screen locked")
        self.assertContains(response, "after 15 minutes without activity")
        # Brand-only: no navigation, no patient search, no idle warning on the lock page itself.
        self.assertNotContains(response, 'id="appbar-find"')
        self.assertNotContains(response, 'id="idle-warning"')

    # --- manual lock, keepalive and help (spec 08 §9.1, §3.6) ---

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_lock_button_locks_and_is_audited(self):
        client = self._full_sign_in()
        response = client.post(reverse("session_lock"), {"action": "lock", "next": "/patients/search/"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response["Location"]).path, reverse("session_lock"))
        self.assertEqual(parse_qs(urlsplit(response["Location"]).query), {"next": ["/patients/search/"]})
        self.assertIn(("SignOut", "SessionLock"), self.audit_objects)
        # Every other page now goes to the lock screen until the password is given.
        blocked = client.get(reverse("account_change_password"))
        self.assertEqual(urlsplit(blocked["Location"]).path, reverse("session_lock"))
        page = client.get(reverse("session_lock") + "?next=/")
        self.assertContains(page, "Screen locked")
        self.assertNotContains(page, "without activity")
        response = client.post(reverse("session_lock"), {"password": self.password, "next": "/accounts/password/change/"})
        self.assertRedirects(response, "/accounts/password/change/", fetch_redirect_response=False)
        self.assertEqual(client.get(reverse("account_change_password")).status_code, 200)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_unlocked_session_cannot_open_the_lock_page_or_get_it_any_other_way(self):
        client = self._full_sign_in()
        self.assertRedirects(client.get(reverse("session_lock")), reverse("staff_home"), fetch_redirect_response=False)
        response = client.post(reverse("session_lock"), {"password": self.password})
        self.assertRedirects(response, reverse("staff_home"), fetch_redirect_response=False)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_keepalive_extends_an_open_session_only(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 840
        session.save()
        self.assertEqual(client.get(reverse("session_keepalive")).status_code, 405)
        response = client.post(reverse("session_keepalive"))
        self.assertEqual(response.status_code, 204)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertAlmostEqual(client.session[SESSION_LAST_ACTIVE], time.time(), delta=5)
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        late = client.post(reverse("session_keepalive"))
        self.assertEqual(late.status_code, 302)
        self.assertEqual(urlsplit(late["Location"]).path, reverse("session_lock"))
        self.assertEqual(Client().post(reverse("session_keepalive")).status_code, 401)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_help_stays_reachable_while_locked_without_counting_as_activity(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = idle_since = time.time() - 901
        session.save()
        response = client.get(reverse("help"))
        self.assertContains(response, "Screen lock")
        self.assertNotContains(response, 'id="appbar-find"')
        self.assertNotContains(response, 'id="idle-warning"')
        self.assertEqual(client.session[SESSION_LAST_ACTIVE], idle_since)
        self.assertEqual(urlsplit(client.get(reverse("account_change_password"))["Location"]).path, reverse("session_lock"))

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_signed_in_pages_carry_the_idle_warning(self):
        client = self._full_sign_in()
        page = client.get(reverse("account_change_password"))
        self.assertContains(page, 'id="idle-warning"')
        self.assertContains(page, 'data-idle-seconds="900"')
        self.assertContains(page, "Unsaved changes are lost when it locks.")

    # --- re-auth on lock screen ---

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_correct_password_unlocks_and_redirects_to_destination(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        started, old_key = session[SESSION_STARTED_AT], session.session_key
        response = client.post(
            reverse("session_lock"),
            {"password": self.password, "next": "/patients/search/"},
        )
        self.assertRedirects(response, "/patients/search/", fetch_redirect_response=False)
        # Last-active was refreshed.
        self.assertAlmostEqual(client.session[SESSION_LAST_ACTIVE], time.time(), delta=5)
        self.assertIn(("SignIn", "SessionUnlock"), self.audit_objects)
        self.assertEqual(client.session[SESSION_STARTED_AT], started)
        self.assertNotEqual(client.session.session_key, old_key)

    def test_failed_audit_does_not_unlock_session(self):
        client = self._full_sign_in()
        session = client.session
        last_active = time.time() - 901
        session[SESSION_LAST_ACTIVE] = last_active
        session.save()
        for correct in (True, False):
            with self.subTest(correct_password=correct):
                password = self.password if correct else secrets.token_urlsafe(24)
                with patch("accounts.audit.record_security_event", side_effect=DatabaseError):
                    response = client.post(reverse("session_lock"), {"password": password})
                self.assertEqual(response.status_code, 503)
                self.assertIn("no-store", response["Cache-Control"])
                self.assertEqual(client.session[SESSION_LAST_ACTIVE], last_active)
                self.assertEqual(client.session.session_key, session.session_key)
        self.assertIn(reverse("session_lock"), client.get(reverse("mfa_index"))["Location"])

    @override_settings(AXES_FAILURE_LIMIT=1)
    def test_axes_lockout_response_is_private(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        response = client.post(
            reverse("session_lock"), {"password": secrets.token_urlsafe(24)}, HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.status_code, 429)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("private", response["Cache-Control"])
        self.assertEqual(client.session.session_key, session.session_key)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_wrong_password_shows_error_and_stays_locked(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        response = client.post(
            reverse("session_lock"),
            {"password": "definitely_wrong_pw!", "next": "/"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Incorrect password")
        self.assertIn("SignInFailed", self.attempted_events)
        # Still signed in.
        self.assertIn(SESSION_KEY, client.session)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_external_next_url_rejected_falls_back_to_root(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        response = client.post(
            reverse("session_lock"),
            {"password": self.password, "next": "http://evil.example.com/steal"},
        )
        self.assertRedirects(response, "/", fetch_redirect_response=False)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_protocol_relative_next_url_rejected(self):
        client = self._full_sign_in()
        session = client.session
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        response = client.post(
            reverse("session_lock"),
            {"password": self.password, "next": "//evil.example.com/"},
        )
        self.assertRedirects(response, "/", fetch_redirect_response=False)

    # --- hard 12-hour expiry ---

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_hard_expiry_logs_out_and_redirects_to_login(self):
        client = self._full_sign_in()
        session = client.session
        # Simulate session that started 12 hours and 1 second ago.
        session[SESSION_STARTED_AT] = time.time() - 43201
        session[SESSION_LAST_ACTIVE] = time.time() - 1   # recently active, not idle-locked
        session.save()
        response = client.get(reverse("mfa_index"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("account_login"), response["Location"])
        # Session is gone (full logout).
        self.assertNotIn(SESSION_KEY, client.session)
        # A forced sign-out is recorded like any other (sweep AT-09).
        self.assertIn(("SignOut", "SessionLimit"), self.audit_objects)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_hard_expiry_takes_precedence_over_idle_lock(self):
        client = self._full_sign_in()
        session = client.session
        # Both conditions true: hard expiry should win (full logout, not lock screen).
        session[SESSION_STARTED_AT] = time.time() - 43201
        session[SESSION_LAST_ACTIVE] = time.time() - 901
        session.save()
        response = client.get(reverse("mfa_index"))
        self.assertRedirects(response, reverse("account_login"), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, client.session)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_session_within_hard_limit_allowed(self):
        client = self._full_sign_in()
        session = client.session
        # Started 11 hours 59 minutes ago — just inside the limit.
        session[SESSION_STARTED_AT] = time.time() - 43139
        session[SESSION_LAST_ACTIVE] = time.time() - 1
        session.save()
        response = client.get(reverse("mfa_index"))
        self.assertEqual(response.status_code, 200)

    # --- session timestamps set at sign-in and enrollment ---

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_mfa_sign_in_sets_session_timestamps(self):
        client = self._full_sign_in()
        self.assertIn(SESSION_STARTED_AT, client.session)
        self.assertIn(SESSION_LAST_ACTIVE, client.session)
        self.assertAlmostEqual(client.session[SESSION_STARTED_AT], time.time(), delta=10)

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_totp_enrollment_sets_session_timestamps(self):
        client, _secret = self._enroll_totp()
        # After enrollment the session should have both timestamps.
        self.assertIn(SESSION_STARTED_AT, client.session)
        self.assertIn(SESSION_LAST_ACTIVE, client.session)

    # --- enrollment flow not disrupted by lock ---

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_unenrolled_user_reaches_totp_setup_without_lock_check(self):
        """A new user with no TOTP must not be caught by idle/hard-expiry check."""
        client = Client()
        client.post(reverse("account_login"), {"login": self.user.username, "password": self.password})
        self.assertIn(SESSION_STARTED_AT, client.session)
        self.assertIn(SESSION_LAST_ACTIVE, client.session)
        self.assertIsNone(client.session[SESSION_TOTP_ID])
        # Enrollment redirect still works.
        response = client.get(reverse("mfa_activate_totp"))
        # allauth asks for re-authentication before showing the setup page.
        self.assertEqual(response.status_code, 302)
        self.assertIn("reauthenticate", response["Location"])

    # --- legacy sessions require fresh MFA ---

    @override_settings(STAFF_IDLE_LOCK_SECONDS=900, STAFF_SESSION_MAX_SECONDS=43200)
    def test_missing_timestamps_require_fresh_sign_in(self):
        """The app cannot enforce the absolute deadline for a legacy session."""
        client = self._full_sign_in()
        # Remove the timestamps to simulate a pre-feature session.
        session = client.session
        del session[SESSION_STARTED_AT]
        del session[SESSION_LAST_ACTIVE]
        session.save()
        response = client.get(reverse("mfa_index"))
        self.assertRedirects(response, reverse("account_login"), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, client.session)


if __name__ == "__main__":
    sys.exit(bool(DiscoverRunner(verbosity=2).run_tests([__name__])))
