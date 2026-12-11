"""Account pages offer only what staff accounts have: no email, sign-up or emailed reset (D5, US-05)."""
from django.test import SimpleTestCase


class AccountPageTests(SimpleTestCase):
    def test_email_and_reset_routes_are_closed(self):
        for url in ("/accounts/email/", "/accounts/confirm-email/", "/accounts/confirm-email/abc/",
                    "/accounts/password/reset/", "/accounts/password/reset/done/"):
            for method in (self.client.get, self.client.post):
                with self.subTest(url=url, method=method.__name__):
                    self.assertEqual(method(url).status_code, 404)

    def test_sign_in_page_uses_the_staff_layout_without_dead_links(self):
        response = self.client.get("/accounts/login/")
        self.assertContains(response, "staff/shell.css")
        self.assertContains(response, "Skip to main content")
        for text in ("sign up", "Forgot your password", "Change Email", "/accounts/password/reset/"):
            self.assertNotContains(response, text)
