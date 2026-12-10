"""Browsers send an Origin header on form posts; Django's test client does not unless told to."""
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import Client, SimpleTestCase
from django.urls import reverse

from accounts.models import Role, StaffUser
from patients import service
from patients.test_search import without_database_mfa_gate


@without_database_mfa_gate
class CsrfOriginTests(SimpleTestCase):
    def setUp(self):
        actor = StaffUser(id=7, username="synthetic_staff", role_code=Role.FRONT_DESK)
        self.enterContext(patch("django.contrib.auth.get_user", return_value=actor))
        self.enterContext(patch.object(service, "search_patients", return_value=[]))
        self.client = Client(enforce_csrf_checks=True)
        self.url = reverse("patients:search")

    def post_with_origin(self, origin):
        token = self.client.get(self.url).cookies["csrftoken"].value
        data = {"csrfmiddlewaretoken": token, "last_name_prefix": "Example"}
        return self.client.post(self.url, data, HTTP_ORIGIN=origin)

    def test_post_from_the_site_origin_is_accepted(self):
        self.assertEqual(self.post_with_origin("http://testserver").status_code, 200)

    def test_post_with_a_null_origin_is_refused(self):
        self.assertEqual(self.post_with_origin("null").status_code, 403)

    def test_no_page_asks_the_browser_to_send_a_null_origin(self):
        """A no-referrer policy makes browsers send `Origin: null` on form posts."""
        templates = list(Path(settings.BASE_DIR).glob("*/templates/**/*.html"))
        self.assertTrue(templates)
        for template in templates:
            with self.subTest(template=str(template.relative_to(settings.BASE_DIR))):
                self.assertNotIn("no-referrer", template.read_text(encoding="utf-8"))
        self.assertNotEqual(self.client.get(self.url)["Referrer-Policy"], "no-referrer")
