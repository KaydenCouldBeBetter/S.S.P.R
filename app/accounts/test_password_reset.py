"""US-05 password reset pages: confirmation, one-time hand-off, denials. SQL and the service are stubbed.

The live hash, session and ledger checks run against SQL Server in tests/check_password_reset.py.
"""

import json
import re
import time
from datetime import datetime, timezone
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from accounts import staff_admin, staff_admin_views
from accounts.models import Role, StaffUser
from patients.test_search import without_database_mfa_gate

TEMPORARY_PASSWORD = "maple-river-quartz-lantern-47"
EXPIRES_AT = datetime(2026, 12, 11, 21, 5, tzinfo=timezone.utc)
FINGERPRINT = "f" * 64
CSRF_SECRET = "c" * 32


def target(**overrides):
    account = StaffUser(pk=9, username="synthetic_nurse", first_name="Synthetic", last_name="Nurse",
                        role_code=Role.NURSE, **overrides)
    account.has_totp = False
    account.account_status = "disabled" if overrides.get("is_active") is False else "active"
    account.locked_until = None
    return account


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache",
                   SESSION_SERIALIZER="django.contrib.sessions.serializers.JSONSerializer")
@without_database_mfa_gate
class PasswordResetPageTests(SimpleTestCase):
    def setUp(self):
        self.admin = StaffUser(id=7, username="synthetic_admin", role_code=Role.SYSTEM_ADMIN)
        self.get_user = self.enterContext(patch("django.contrib.auth.get_user", return_value=self.admin))
        self.account = target()
        self.enterContext(patch.object(staff_admin_views, "get_object_or_404", side_effect=lambda *a, **k: self.account))
        self.enterContext(patch.object(staff_admin, "require_staff_admin", side_effect=self.require_admin))
        self.fingerprint = self.enterContext(patch.object(staff_admin, "reset_fingerprint", return_value=FINGERPRINT))
        self.reset = self.enterContext(patch.object(staff_admin, "reset_staff_password", side_effect=self.issue))
        self.audit = self.enterContext(patch.object(staff_admin_views, "require_security_event"))
        self.client = Client(enforce_csrf_checks=True)
        self.url = reverse("staff_admin_reset_password", args=[9])
        self.detail = reverse("staff_admin_detail", args=[9])

    def require_admin(self, request, *, lock=False):
        if request.user.role_code != Role.SYSTEM_ADMIN:
            raise staff_admin.StaffAdminDenied("no")
        return request.user.pk

    def issue(self, request, *, target_id, expected_fingerprint):
        return staff_admin.CreatedStaffAccount(target_id, TEMPORARY_PASSWORD, EXPIRES_AT)

    def post(self, url=None, client=None, **data):
        client = client or self.client
        client.cookies["csrftoken"] = CSRF_SECRET
        data["csrfmiddlewaretoken"] = CSRF_SECRET
        # Like the real form, send the nonce of the latest confirmation page unless a test says otherwise.
        slot = client.session.get(staff_admin_views.RESET_CONFIRMATION)
        data.setdefault("confirmation", slot["nonce"] if slot else "")
        return client.post(url or self.url, data)

    def form_nonce(self, response):
        return re.search(r'name="confirmation" value="([^"]+)"', response.content.decode())[1]

    def confirm_and_post(self):
        self.client.get(self.url)
        return self.post()

    def test_signed_out_requests_redirect_to_sign_in_and_do_nothing(self):
        self.get_user.return_value = AnonymousUser()
        for method in (self.client.get, self.post):
            with self.subTest(method=method.__name__):
                response = method(self.url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.url.startswith(reverse("account_login")))
        self.reset.assert_not_called()
        self.fingerprint.assert_not_called()
        self.audit.assert_not_called()

    def test_other_roles_are_refused_with_one_patient_free_denial_and_no_reset(self):
        for role in (Role.NURSE, Role.PROVIDER, Role.BILLING, Role.PRACTICE_MANAGER, Role.FRONT_DESK):
            self.get_user.return_value = StaffUser(id=8, username="synthetic_other", role_code=role)
            for method in ("get", "post"):
                with self.subTest(role=role, method=method):
                    self.audit.reset_mock()
                    response = self.post() if method == "post" else self.client.get(self.url)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.content, b"Only an active System Admin can administer staff accounts.")
                    self.audit.assert_called_once()
                    self.assertEqual(self.audit.call_args.args[1:3], ("AccessDenied", "Denied"))
                    self.assertEqual(self.audit.call_args.kwargs["object_type"], "StaffAdmin")
        self.reset.assert_not_called()
        self.fingerprint.assert_not_called()

    def test_the_confirmation_page_explains_the_reset_and_writes_nothing(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        for text in ("Reset Synthetic Nurse’s password?", "shown once", "current password stops working",
                     "must choose a new password", "doesn’t unlock the account", "in person", "Cancel",
                     'name="csrfmiddlewaretoken"', f'action="{self.url}"'):
            self.assertContains(response, text)
        self.assertNotContains(response, TEMPORARY_PASSWORD)
        self.reset.assert_not_called()
        self.fingerprint.assert_called_once()
        slot = self.client.session[staff_admin_views.RESET_CONFIRMATION]
        self.assertEqual((slot["staff_id"], slot["fingerprint"]), (9, FINGERPRINT))

    def test_a_post_without_a_current_confirmation_goes_back_to_the_confirmation_page(self):
        response = self.post()
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.reset.assert_not_called()
        self.assertContains(self.client.get(self.url), "Confirm the password reset again.")

    def test_stale_other_account_and_replayed_confirmations_are_refused(self):
        self.client.get(self.url)
        session = self.client.session
        session[staff_admin_views.RESET_CONFIRMATION]["staff_id"] = 10
        session.save()
        self.assertRedirects(self.post(), self.url, fetch_redirect_response=False)
        self.client.get(self.url)
        session = self.client.session
        session[staff_admin_views.RESET_CONFIRMATION]["issued"] = time.time() - 11 * 60
        session.save()
        self.assertRedirects(self.post(), self.url, fetch_redirect_response=False)
        self.reset.assert_not_called()

    def test_an_older_confirmation_page_cannot_spend_a_newer_one(self):
        first = self.form_nonce(self.client.get(self.url))
        second = self.form_nonce(self.client.get(self.url))
        self.assertNotEqual(first, second)
        refused = self.post(confirmation=first)
        self.assertRedirects(refused, self.detail, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.detail), "That confirmation page is out of date.")
        self.reset.assert_not_called()
        self.assertEqual(self.client.session[staff_admin_views.RESET_CONFIRMATION]["nonce"], second,
                         "The newer confirmation must survive the refused submit.")
        # The page that is current still works, once.
        done = self.post(confirmation=second)
        self.assertContains(done, TEMPORARY_PASSWORD)
        self.reset.assert_called_once()

    def test_a_missing_or_wrong_nonce_is_refused_without_spending_the_confirmation(self):
        nonce = self.form_nonce(self.client.get(self.url))
        for submitted in ("", "x" * 24, nonce[:-1]):
            with self.subTest(nonce=submitted):
                self.assertRedirects(self.post(confirmation=submitted), self.detail, fetch_redirect_response=False)
        self.reset.assert_not_called()
        self.assertEqual(self.client.session[staff_admin_views.RESET_CONFIRMATION]["nonce"], nonce)

    def test_the_form_carries_the_nonce_and_the_hand_off_shows_the_deadline(self):
        page = self.client.get(self.url)
        self.assertEqual(self.form_nonce(page), self.client.session[staff_admin_views.RESET_CONFIRMATION]["nonce"])
        self.assertContains(page, "works for 24 hours")
        self.assertNotContains(page, FINGERPRINT)
        handoff = self.post()
        self.assertContains(handoff, "Expires 12/11/2026 9:05 PM UTC.")
        self.assertNotContains(self.client.get(self.detail), "Expires 12/11/2026")

    def test_a_confirmed_post_hands_the_password_over_once_in_a_private_response(self):
        response = self.confirm_and_post()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'<code id="temporary-password">{TEMPORARY_PASSWORD}</code>')
        self.assertContains(response, "Password reset.")
        self.assertContains(response, "This password won’t be shown again.")
        self.assertContains(response, "Their old password and any open session no longer work.")
        self.assertNotContains(response, "Account created.")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertFalse(response.has_header("Location"))
        self.reset.assert_called_once()
        self.assertEqual(self.reset.call_args.kwargs, {"target_id": 9, "expected_fingerprint": FINGERPRINT})
        # Nothing the browser can fetch again, and nothing in the session, holds the password.
        self.assertNotIn(TEMPORARY_PASSWORD, json.dumps(dict(self.client.session)))
        # The confirmation was spent: repeating the POST doesn't issue a second password.
        self.assertRedirects(self.post(), self.url, fetch_redirect_response=False)
        self.reset.assert_called_once()
        for page in (self.client.get(self.url), self.client.get(self.detail)):
            self.assertNotContains(page, TEMPORARY_PASSWORD)

    def test_the_handoff_describes_the_authenticator_path_for_an_enrolled_account(self):
        self.account.has_totp = True
        response = self.confirm_and_post()
        self.assertContains(response, "enter the code from their authenticator")
        self.assertNotContains(response, "set up an authenticator")

    def test_service_refusals_go_back_to_the_account_with_a_plain_message(self):
        for error, text in (
            (staff_admin.StaffAdminInvalid("Use Change password to change your own password."),
             "Use Change password to change your own password."),
            (staff_admin.StaffAdminConflict("private"), "password changed after you confirmed"),
        ):
            with self.subTest(error=type(error).__name__):
                self.reset.side_effect = error
                response = self.confirm_and_post()
                self.assertRedirects(response, self.detail, fetch_redirect_response=False)
                self.assertContains(self.client.get(self.detail), text)
                self.assertNotContains(self.client.get(self.detail), "private")

    def test_failures_show_no_detail_and_no_password(self):
        for error, status in ((staff_admin.StaffAdminUnavailable("secret"), 503),
                              (staff_admin.StaffAccountNotFound("secret"), 404)):
            with self.subTest(error=type(error).__name__):
                self.reset.side_effect = error
                response = self.confirm_and_post()
                self.assertEqual(response.status_code, status)
                self.assertNotIn(b"secret", response.content)
                self.assertNotIn(TEMPORARY_PASSWORD.encode(), response.content)

    def test_the_confirmation_get_refuses_the_admins_own_and_disabled_accounts(self):
        self.fingerprint.side_effect = staff_admin.StaffAdminInvalid("This account is disabled, so its password can't be reset.")
        response = self.client.get(self.url)
        self.assertRedirects(response, self.detail, fetch_redirect_response=False)
        self.assertNotIn(staff_admin_views.RESET_CONFIRMATION, self.client.session)

    def test_posts_need_a_csrf_token_and_a_real_origin(self):
        self.client.cookies["csrftoken"] = CSRF_SECRET
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.assertEqual(
            self.client.post(self.url, {"csrfmiddlewaretoken": CSRF_SECRET}, HTTP_ORIGIN="null").status_code, 403)
        self.reset.assert_not_called()

    def test_the_account_page_offers_a_reset_only_for_another_active_account(self):
        reset_link = f'href="{self.url}"'
        self.assertContains(self.client.get(self.detail), reset_link)
        self.account = target(is_active=False)
        self.assertNotContains(self.client.get(self.detail), reset_link)
        self.account = target()
        self.account.pk = self.admin.pk
        self.assertNotContains(self.client.get(self.detail), reset_link)

    def test_pages_with_forms_use_a_same_origin_referrer_policy(self):
        pages = {"confirmation": self.client.get(self.url), "handoff": self.confirm_and_post()}
        for name, response in pages.items():
            with self.subTest(page=name):
                body = response.content.decode()
                self.assertIn('<meta name="referrer" content="same-origin">', body)
                self.assertNotIn("no-referrer", body)
                self.assertNotEqual(response.get("Referrer-Policy"), "no-referrer")
        self.assertIn("<form", pages["confirmation"].content.decode())
