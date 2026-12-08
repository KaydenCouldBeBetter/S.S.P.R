"""Tests for issue #9: each staff role lands on a page it can use after sign-in.

Calls the view directly with a request factory, so there is no database, no MFA and no audit
write. The point is the redirect target for all seven roles and that nothing reaches search for
a role that search refuses.
"""
import os
import secrets
import sys
from pathlib import Path
from unittest.mock import patch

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

from django.contrib.auth.models import AnonymousUser  # noqa: E402
from django.test import RequestFactory, SimpleTestCase  # noqa: E402
from django.test.runner import DiscoverRunner  # noqa: E402
from django.urls import NoReverseMatch, reverse  # noqa: E402

from accounts.home import home_url  # noqa: E402
from accounts.models import Role, StaffUser  # noqa: E402
from config.urls import staff_home  # noqa: E402


def _route_exists(name):
    try:
        reverse(name)
    except NoReverseMatch:
        return False
    return True


class StaffHomeTests(SimpleTestCase):
    def _get(self, role, query=""):
        request = RequestFactory().get("/" + query)
        request.user = StaffUser(username="home_user", role_code=role)
        return staff_home(request)

    def test_search_roles_land_on_patient_search(self):
        for role in (Role.FRONT_DESK, Role.MEDICAL_ASSISTANT, Role.NURSE, Role.PROVIDER):
            with self.subTest(role=role):
                response = self._get(role)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse("patients:search"))

    def test_system_admin_lands_on_accounts(self):
        response = self._get(Role.SYSTEM_ADMIN)
        self.assertEqual(response["Location"], reverse("staff_admin_accounts"))

    def test_billing_prefers_reports_and_falls_back_to_search(self):
        response = self._get(Role.BILLING)
        expected = reverse("reports:index") if _route_exists("reports:index") else reverse("patients:search")
        self.assertEqual(response["Location"], expected)

    def test_practice_manager_never_lands_on_patient_search(self):
        response = self._get(Role.PRACTICE_MANAGER)
        if _route_exists("reports:index"):
            self.assertEqual(response["Location"], reverse("reports:index"))
        else:
            # No reports page yet: a plain page, never the search denial.
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"You are signed in", response.content)

    def test_only_search_roles_are_sent_to_search(self):
        search = reverse("patients:search")
        for role in (Role.PRACTICE_MANAGER, Role.SYSTEM_ADMIN):
            with self.subTest(role=role):
                self.assertNotEqual(home_url(role), search)

    def test_redirect_never_forwards_a_query_string(self):
        for role in Role.values:
            with self.subTest(role=role):
                response = self._get(role, "?q=sensitive&next=/x")
                self.assertNotIn("sensitive", response.get("Location", ""))
                self.assertNotIn("?", response.get("Location", ""))
                self.assertNotIn(b"sensitive", response.content)

    def test_unknown_role_gets_the_plain_page(self):
        response = self._get("Unknown")
        self.assertEqual(response.status_code, 200)

    def test_anonymous_visitor_goes_through_search_to_sign_in(self):
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        self.assertEqual(staff_home(request)["Location"], reverse("patients:search"))

    def test_home_is_not_cached(self):
        self.assertIn("no-store", self._get(Role.NURSE)["Cache-Control"])

    def test_every_role_has_a_decision(self):
        # A new role must be added to the map on purpose, not fall through by accident.
        from accounts.home import _HOME_ROUTES
        self.assertEqual(set(_HOME_ROUTES), set(Role.values))


if __name__ == "__main__":
    runner = DiscoverRunner(verbosity=1)
    sys.exit(bool(runner.run_tests(["__main__"])))
