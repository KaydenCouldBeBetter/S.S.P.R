from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from . import audit


class AuditUsernameTests(SimpleTestCase):
    def test_a_name_shaped_like_a_username_is_kept(self):
        for name in ("rfontaine", "t.salas", "front_desk-2", "a+b@c"):
            self.assertEqual(audit.audit_username(name), name)

    def test_anything_else_becomes_a_fixed_label(self):
        # A full name or other text typed into the username box must not reach the append-only log.
        for name in ("jane smith", "Synthetic Patient, 1990-01-02", "o'neil", "x\ny", ""):
            self.assertEqual(audit.audit_username(name), audit.NOT_A_USERNAME)
        self.assertIsNone(audit.audit_username(None))

    def test_the_security_log_receives_the_label_not_the_text(self):
        cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch.object(audit, "connections", {"default": connection}):
            audit.record_security_event(RequestFactory().post("/"), "SignInFailed", "Failure", username="jane smith")
        params = cursor.execute.call_args.args[1]
        self.assertIn(audit.NOT_A_USERNAME, params)
        self.assertNotIn("jane smith", params)
