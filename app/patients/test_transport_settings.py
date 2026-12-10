"""NFR-09: the serving settings require HTTPS; only the loopback settings turn that off."""
from django.test import SimpleTestCase

from config.settings import base


class TransportSettingsTests(SimpleTestCase):
    def test_serving_settings_redirect_to_https_and_keep_cookies_secure(self):
        self.assertTrue(base.SECURE_SSL_REDIRECT)
        self.assertGreater(base.SECURE_HSTS_SECONDS, 0)
        self.assertTrue(base.SESSION_COOKIE_SECURE)
        self.assertTrue(base.CSRF_COOKIE_SECURE)
