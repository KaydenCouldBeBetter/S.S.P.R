from datetime import date
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.db import DatabaseError
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse
from django.views.debug import ExceptionReporter

from accounts.models import Role, StaffUser

from . import service


def without_database_mfa_gate(test_case):
    """These view tests stub authentication. Real MFA is checked against SQL Server."""
    return override_settings(
        MIDDLEWARE=[
            middleware for middleware in settings.MIDDLEWARE
            if middleware != "accounts.middleware.StaffMfaMiddleware"
        ]
    )(test_case)


@without_database_mfa_gate
class PatientSearchTests(SimpleTestCase):
    def setUp(self):
        self.url = reverse("patients:search")
        self.actor = StaffUser(id=7, username="synthetic_staff", role_code=Role.FRONT_DESK)
        self.get_user = self.enterContext(patch("django.contrib.auth.get_user", return_value=self.actor))
        self.search = self.enterContext(patch.object(service, "search_patients", return_value=[]))

    def test_staff_home_redirects_to_search_without_forwarding_query(self):
        response = self.client.get("/", {"phone": "2025550101"})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)

    def test_exception_report_redacts_search_fields_render_locals_and_cookies(self):
        self.search.return_value = [{"FirstName": "SyntheticRow"}]

        def capture_report(request, template_name, context, **kwargs):
            try:
                raise RuntimeError("Synthetic renderer failure")
            except RuntimeError as error:
                self.report = ExceptionReporter(request, type(error), error, error.__traceback__).get_traceback_text()
            raise RuntimeError("Synthetic renderer failure")

        client = Client(raise_request_exception=False)
        client.cookies["synthetic_cookie"] = "HiddenCookie"
        with patch("patients.views.render", side_effect=capture_report):
            self.assertEqual(client.post(self.url, {"last_name_prefix": "HiddenCriterion"}).status_code, 500)
        self.assertIn("********************", self.report)
        self.assertIn("synthetic_cookie", self.report)
        self.assertNotIn("HiddenCookie", self.report)
        self.assertNotIn("SyntheticRow", self.report)
        self.assertNotIn("HiddenCriterion", self.report)

    def test_signed_out_requests_redirect_to_allauth_with_a_clean_return_path(self):
        self.get_user.return_value = AnonymousUser()
        for method in (self.client.get, self.client.post):
            with self.subTest(method=method.__name__):
                response = method(self.url, query_params={"last_name_prefix": "Example"})
                self.assertEqual(response.status_code, 302)
                location = urlsplit(response["Location"])
                self.assertEqual(location.path, reverse("account_login"))
                self.assertEqual(parse_qs(location.query), {"next": [self.url]})
        self.search.assert_not_called()

    def test_get_ignores_query_string_and_renders_post_form(self):
        response = self.client.get(self.url, {"last_name_prefix": "Example"})
        self.assertContains(response, '<form class="filters search-filters" method="post" action="/patients/search/" autocomplete="off">')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertNotContains(response, "Example")
        self.assertNotContains(response, "Search results")
        self.assertIn("no-store", response["Cache-Control"])
        self.search.assert_not_called()

    def test_post_requires_csrf_and_accepts_the_form_token(self):
        client = Client(enforce_csrf_checks=True)
        client.get(self.url)
        token = client.cookies["csrftoken"].value
        rejected = client.post(self.url, {"last_name_prefix": "Ex"})
        self.assertEqual(rejected.status_code, 403)
        self.search.assert_not_called()
        accepted = client.post(self.url, {"last_name_prefix": "Ex", "csrfmiddlewaretoken": token})
        self.assertContains(accepted, "No patients match. Check the spelling or try date of birth alone.")
        self.search.assert_called_once_with(self.actor, last_name_prefix="Ex", date_of_birth=None, phone=None)

    def test_post_uses_only_cleaned_criteria_and_authenticated_actor(self):
        self.search.return_value = [{
            "PatientId": 8675309,
            "FirstName": "<script>test</script>",
            "MiddleName": "Q.",
            "LastName": "Example",
            "DateOfBirth": date(2001, 2, 3),
            "Phone": "2025550101",
        }]
        response = self.client.post(self.url, {
            "last_name_prefix": " Ex ",
            "date_of_birth": "2001-02-03",
            "phone": "2025550101",
            "actor": "99",
            "role_code": "Provider",
        })
        self.search.assert_called_once_with(
            self.actor, last_name_prefix="Ex", date_of_birth=date(2001, 2, 3), phone="2025550101"
        )
        self.assertContains(response, "EXAMPLE, &lt;script&gt;test&lt;/script&gt; Q.")
        self.assertNotContains(response, "<script>test</script>")
        workspace = reverse("patients:open_front_desk")
        self.assertContains(response, f'action="{workspace}"')
        self.assertContains(response, 'name="patient_id" value="8675309"')
        self.assertNotContains(response, ">8675309</td>")
        self.assertContains(response, "<td data-label=\"Date of birth\">Feb 3, 2001 (")
        self.assertContains(response, "<td data-label=\"Phone\">(202) 555-0101</td>")
        self.assertContains(response, "1 patient matches ‘Ex’")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotIn("Location", response)

    def test_invalid_criteria_never_call_service(self):
        invalid_criteria = (
            {},
            {"last_name_prefix": " E "},
            {"last_name_prefix": "E" * 61},
            {"last_name_prefix": "𐐀" * 31},
            {"date_of_birth": "2001-02-29"},
            {"phone": "202-555-010"},
            {"phone": "2-202-555-0101"},
            {"phone": "202 555 0101 x2"},
            {"phone": "٢٠٢٥٥٥٠١٠١"},
            {"last_name_prefix": "Ex", "phone": "202"},
        )
        for criteria in invalid_criteria:
            with self.subTest(criteria=criteria):
                response = self.client.post(self.url, criteria)
                self.assertNotContains(response, "Search results", status_code=400)
        self.search.assert_not_called()

    def test_alternative_criteria_and_literal_wildcards(self):
        cases = (
            ({"last_name_prefix": "%%"}, {"last_name_prefix": "%%", "date_of_birth": None, "phone": None}),
            (
                {"last_name_prefix": "E", "date_of_birth": "2001-02-03"},
                {"last_name_prefix": "E", "date_of_birth": date(2001, 2, 3), "phone": None},
            ),
            ({"phone": "2025550101"}, {"last_name_prefix": None, "date_of_birth": None, "phone": "2025550101"}),
            ({"phone": "(202) 555-0101"}, {"last_name_prefix": None, "date_of_birth": None, "phone": "2025550101"}),
            ({"phone": "+1 202.555.0101"}, {"last_name_prefix": None, "date_of_birth": None, "phone": "2025550101"}),
            ({"phone": "1-202-555-0101"}, {"last_name_prefix": None, "date_of_birth": None, "phone": "2025550101"}),
        )
        for submitted, cleaned in cases:
            with self.subTest(submitted=submitted):
                response = self.client.post(self.url, submitted)
                self.assertContains(response, "No patients match. Check the spelling or try date of birth alone.")
                self.search.assert_called_once_with(self.actor, **cleaned)
                self.search.reset_mock()

    def test_eligible_roles_reach_the_same_service(self):
        for role in (Role.PROVIDER, Role.NURSE, Role.MEDICAL_ASSISTANT, Role.FRONT_DESK, Role.BILLING):
            with self.subTest(role=role):
                self.actor.role_code = role
                response = self.client.post(self.url, {"last_name_prefix": "Ex"})
                self.assertEqual(response.status_code, 200)
                self.search.assert_called_once_with(
                    self.actor, last_name_prefix="Ex", date_of_birth=None, phone=None
                )
                self.search.reset_mock()

    def test_service_errors_use_fixed_messages(self):
        audit = self.enterContext(patch.object(service, "audit_web_role_denial"))
        cases = (
            (service.PatientSearchDenied, 403, "You do not have access to patient search."),
            (service.PatientSearchInvalid, 400, "Check the search fields and try again."),
            (service.PatientSearchUnavailable, 503, "Patient search is temporarily unavailable."),
        )
        for error, status, message in cases:
            with self.subTest(status=status):
                self.search.side_effect = error("Private backend detail")
                with self.assertLogs("django.request", level="WARNING") as logs:
                    response = self.client.post(self.url, {"last_name_prefix": "SyntheticPrefix"})
                self.assertContains(response, message, status_code=status)
                self.assertNotContains(response, "Private backend detail", status_code=status)
                self.assertNotContains(response, "Search results", status_code=status)
                self.assertIn("no-store", response["Cache-Control"])
                self.assertNotIn("Private backend detail", "\n".join(logs.output))
                self.assertNotIn("SyntheticPrefix", "\n".join(logs.output))
        audit.assert_not_called()

    def test_other_http_methods_are_rejected(self):
        response = self.client.put(self.url, {"last_name_prefix": "Ex"})
        self.assertEqual(response.status_code, 405)
        self.search.assert_not_called()


@without_database_mfa_gate
class PatientSearchServiceIntegrationTests(SimpleTestCase):
    def setUp(self):
        self.url = reverse("patients:search")
        self.actor = StaffUser(id=7, username="synthetic_staff", role_code=Role.FRONT_DESK)
        self.enterContext(patch("django.contrib.auth.get_user", return_value=self.actor))

    def test_page_passes_authenticated_staff_through_real_service(self):
        birth_date = date(2001, 2, 3)
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.description = [
            ("PatientId",), ("FirstName",), ("MiddleName",),
            ("LastName",), ("DateOfBirth",), ("Phone",),
        ]
        cursor.fetchall.return_value = [(19, "Synthetic", None, "Example", birth_date, "2025550101")]
        cursor.nextset.return_value = None
        connection = Mock(in_atomic_block=False)
        connection.get_autocommit.return_value = True
        connection.cursor.return_value = cursor

        with patch.object(service, "connections", {"rt_frontdesk": connection}):
            response = self.client.post(self.url, {"last_name_prefix": "Ex", "date_of_birth": "2001-02-03"})

        self.assertContains(response, '<span class="patient-name">EXAMPLE, Synthetic</span>')
        self.assertEqual(cursor.execute.call_args.args[1], (self.actor.pk, "Ex", birth_date, None))

    def test_real_service_audits_web_role_denial_without_opening_a_search_connection(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        connection = Mock(in_atomic_block=False)
        connection.get_autocommit.return_value = True
        connection.cursor.return_value = cursor
        with patch.object(service, "connections") as connections:
            connections.__getitem__.return_value = connection
            response = self.client.post(self.url, {"last_name_prefix": "Ex", "phone": "2025550101"})

        self.assertContains(response, "You do not have access to patient search.", status_code=403)
        connections.__getitem__.assert_called_once_with("default")
        cursor.execute.assert_called_once()
        query, params = cursor.execute.call_args.args
        self.assertIn("EXEC audit.usp_LogSecurityEvent", query)
        self.assertEqual(params, ("AccessDenied", "Denied", self.actor.pk, "Patient_Search"))

    def test_denial_audit_failure_returns_safe_unavailable_response(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        with patch.object(service, "connections") as connections:
            connections.__getitem__.side_effect = DatabaseError("Private audit diagnostics")
            response = self.client.post(self.url, {"last_name_prefix": "Ex"})

        self.assertContains(response, "Patient search is temporarily unavailable.", status_code=503)
        self.assertNotContains(response, "Private audit diagnostics", status_code=503)
