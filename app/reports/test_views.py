from datetime import date, datetime
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.test import Client, SimpleTestCase
from django.urls import reverse

from accounts.models import Role, StaffUser
from patients.test_search import without_database_mfa_gate
from reports import service

_PROVIDERS = [("", "All providers"), (3, "Provider, Synthetic, MD")]


def billing_rows():
    return [{
        "EncounterId": 41, "VisitDate": date(2026, 12, 5), "PatientId": 8, "FirstName": "Example",
        "LastName": "=Sample", "DateOfBirth": date(1958, 11, 2), "PrimaryPayer": "Example Health",
        "PrimaryMemberId": "SYN123", "PrimaryGroup": None, "SecondaryPayer": None, "SecondaryMemberId": None,
        "Provider": "Synthetic Provider", "DiagnosisCodes": "E11.9", "IsSigned": True,
    }]


def event_rows(**overrides):
    return [{
        "AuditEventId": 9, "OccurredAtLocal": datetime(2026, 12, 5, 14, 41), "EventType": "BreakGlass",
        "Outcome": "Success", "Username": "synthetic_ma", "RoleCode": "MedicalAssistant", "ClientIp": "192.0.2.4",
        "ObjectType": "BreakGlassAccess", "ObjectId": None, "PatientId": None, "PatientName": None,
        "BreakGlassReason": None, **overrides,
    }]


@without_database_mfa_gate
class ReportViewTests(SimpleTestCase):
    def setUp(self):
        self.actor = StaffUser(id=7, username="synthetic_staff", role_code=Role.BILLING)
        self.get_user = self.enterContext(patch("django.contrib.auth.get_user", return_value=self.actor))
        self.enterContext(patch("reports.forms.provider_choices", return_value=_PROVIDERS))
        self.deny = self.enterContext(patch.object(service, "audit_report_denial"))
        self.billing = self.enterContext(patch.object(service, "billing_encounters", return_value=billing_rows()))
        self.events = self.enterContext(patch.object(service, "security_events", return_value=event_rows()))
        self.client = Client(enforce_csrf_checks=False)
        self.index = reverse("reports:index")
        self.billing_url = reverse("reports:billing_encounters")
        self.events_url = reverse("reports:security_events")

    def test_signed_out_requests_redirect_to_sign_in_without_running(self):
        self.get_user.return_value = AnonymousUser()
        for url in (self.index, self.billing_url, self.events_url):
            with self.subTest(url=url):
                response = (self.client.get(url) if url == self.index
                            else self.client.post(url, {"from_date": "2026-12-01"}))
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.url.startswith(reverse("account_login")))
                self.assertNotIn("2026", response.url)
        self.billing.assert_not_called()
        self.deny.assert_not_called()

    def test_index_lists_only_the_roles_reports(self):
        for role, shown, hidden in (
            (Role.BILLING, "Encounters for billing", "Security events"),
            (Role.PRACTICE_MANAGER, "Security events", "Encounters for billing"),
        ):
            with self.subTest(role=role):
                self.actor.role_code = role
                response = self.client.get(self.index)
                self.assertContains(response, shown)
                self.assertNotContains(response, hidden)
                self.assertIn("no-store", response["Cache-Control"])
        self.deny.assert_not_called()

    def test_roles_without_reports_are_refused_and_audited(self):
        self.actor.role_code = Role.FRONT_DESK
        response = self.client.get(self.index)
        # A signed-in refusal is the shell's Access denied page (spec 08 §9.7), still uncached.
        self.assertContains(response, "You don't have access to this page", status_code=403)
        self.assertIn("no-store", response["Cache-Control"])
        self.deny.assert_called_once_with(self.actor, "Reports", "127.0.0.1")

    def test_wrong_role_is_audited_with_the_report_code_before_any_run(self):
        for role, url, code in (
            (Role.NURSE, self.billing_url, "RPT-3"), (Role.PROVIDER, self.events_url, "RPT-8"),
            (Role.SYSTEM_ADMIN, self.billing_url, "RPT-3"), (Role.BILLING, self.events_url, "RPT-8"),
        ):
            with self.subTest(role=role, url=url):
                self.deny.reset_mock()
                self.actor.role_code = role
                response = self.client.post(url, {"action": "run"})
                self.assertContains(response, "You do not have access to this report.", status_code=403)
                self.deny.assert_called_once_with(self.actor, code, "127.0.0.1")
        self.billing.assert_not_called()
        self.events.assert_not_called()

    def test_inactive_users_are_refused_without_a_denial_row(self):
        self.actor.is_active = False
        self.assertEqual(self.client.get(self.billing_url).status_code, 403)
        self.deny.assert_not_called()

    def test_denial_audit_failure_is_unavailable(self):
        self.actor.role_code = Role.NURSE
        self.deny.side_effect = service.ReportUnavailable
        self.assertEqual(self.client.get(self.billing_url).status_code, 503)

    def test_get_shows_filters_and_does_not_run(self):
        response = self.client.get(self.billing_url)
        self.assertContains(response, 'name="from_date"')
        self.assertContains(response, "Provider, Synthetic, MD")
        self.assertIn("no-store", response["Cache-Control"])
        self.billing.assert_not_called()

    def test_post_runs_with_cleaned_filters_and_plain_names(self):
        response = self.client.post(self.billing_url, {
            "action": "run", "from_date": "2026-12-01", "to_date": "2026-12-05", "provider_id": "3",
        })
        self.billing.assert_called_once_with(
            self.actor, from_date=date(2026, 12, 1), to_date=date(2026, 12, 5), provider_id=3,
            for_export=False, client_ip="127.0.0.1",
        )
        self.assertContains(response, "1 encounter from 12/01/2026 to 12/05/2026")
        self.assertContains(response, "=Sample, Example")
        self.assertContains(response, "Download CSV")
        self.assertNotContains(response, reverse("patients:open_chart"))

    def test_csv_is_built_from_the_same_audited_call(self):
        response = self.client.post(self.billing_url, {
            "action": "csv", "from_date": "2026-12-05", "to_date": "2026-12-05", "provider_id": "",
        })
        self.billing.assert_called_once_with(
            self.actor, from_date=date(2026, 12, 5), to_date=date(2026, 12, 5), provider_id=None,
            for_export=True, client_ip="127.0.0.1",
        )
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="billing-encounters-2026-12-05.csv"')
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn(b"'=Sample", response.content)

    def test_invalid_filters_show_errors_without_running(self):
        response = self.client.post(self.billing_url, {"from_date": "2026-12-05", "to_date": "2026-12-01"})
        self.assertContains(response, "To must be on or after From.", status_code=400)
        response = self.client.post(self.billing_url, {"from_date": "2026-01-01", "to_date": "2026-12-01"})
        self.assertContains(response, "up to three months", status_code=400)
        response = self.client.post(self.billing_url, {"provider_id": "99"})
        self.assertEqual(response.status_code, 400)
        self.billing.assert_not_called()

    def test_service_failures_show_no_diagnostic(self):
        for error, status in ((service.ReportDenied, 403), (service.ReportInvalid, 400),
                              (service.ReportUnavailable, 503)):
            with self.subTest(error=error):
                self.billing.side_effect = error("Hidden diagnostic")
                response = self.client.post(self.billing_url, {})
                self.assertEqual(response.status_code, status)
                # 403 becomes the Access denied page; the others stay plain text. Neither shows the detail.
                expected = "text/html" if status == 403 else "text/plain"
                self.assertTrue(response["Content-Type"].startswith(expected))
                self.assertNotIn(b"Hidden", response.content)

    def test_security_events_hide_patient_details_for_the_system_admin(self):
        self.actor.role_code = Role.SYSTEM_ADMIN
        response = self.client.post(self.events_url, {"event_type": "BreakGlass"})
        self.events.assert_called_once_with(
            self.actor, from_date=None, to_date=None, event_type="BreakGlass", client_ip="127.0.0.1",
        )
        self.assertContains(response, "Emergency access")
        self.assertContains(response, "Patient details hidden for your role")
        self.assertContains(response, "Medical Assistant")
        self.assertContains(response, "1 event in the last 30 days")
        self.assertContains(response, 'aria-current="page"><svg class="icon" aria-hidden="true"><use href="#i-shield"/></svg>Security events')

    def test_security_events_show_the_patient_and_reason_to_the_manager(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        self.events.return_value = event_rows(PatientId=8, PatientName="Example Sample", BreakGlassReason="Synthetic reason")
        response = self.client.post(self.events_url, {"from_date": "2026-11-06", "to_date": "2026-12-06"})
        self.assertContains(response, "Patient Example Sample")
        self.assertContains(response, "Synthetic reason")
        self.assertContains(response, "1 event from 11/06/2026 to 12/06/2026")
        self.assertNotContains(response, "Patient details hidden")

    def test_security_events_reject_an_unknown_type(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        self.assertEqual(self.client.post(self.events_url, {"event_type": "SignIn"}).status_code, 400)
        self.events.assert_not_called()

    def test_wrong_role_is_refused_and_audited_before_csrf_and_method_checks(self):
        strict = Client(enforce_csrf_checks=True)
        for method, data in (("post", {"action": "run"}), ("post", {"csrfmiddlewaretoken": "x" * 64}),
                             ("put", ""), ("delete", "")):
            with self.subTest(method=method, data=data):
                self.deny.reset_mock()
                self.actor.role_code = Role.NURSE
                response = getattr(strict, method)(self.billing_url, data)
                self.assertContains(response, "You do not have access to this report.", status_code=403)
                self.deny.assert_called_once_with(self.actor, "RPT-3", "127.0.0.1")
        self.deny.reset_mock()
        self.actor.role_code = Role.FRONT_DESK
        response = strict.post(self.index, {})
        self.assertEqual(response.status_code, 403)
        self.deny.assert_called_once_with(self.actor, "Reports", "127.0.0.1")
        self.billing.assert_not_called()

    def test_allowed_role_still_needs_csrf_and_a_supported_method(self):
        strict = Client(enforce_csrf_checks=True)
        response = strict.post(self.billing_url, {"action": "run"})
        self.assertEqual(response.status_code, 403)
        self.assertNotEqual(response.content, b"You do not have access to this report.")
        self.assertEqual(strict.put(self.billing_url).status_code, 405)
        self.assertEqual(strict.post(self.index).status_code, 405)
        page = strict.get(self.billing_url)
        token = page.cookies["csrftoken"].value
        self.assertEqual(strict.post(self.billing_url, {"csrfmiddlewaretoken": token}).status_code, 200)
        self.billing.assert_called_once()
        self.deny.assert_not_called()

    def test_errors_never_echo_submitted_values(self):
        response = self.client.post(self.billing_url, {"provider_id": "SyntheticEcho"})
        self.assertContains(response, "Choose a provider from the list.", status_code=400)
        self.assertNotContains(response, "SyntheticEcho", status_code=400)
        self.actor.role_code = Role.PRACTICE_MANAGER
        response = self.client.post(self.events_url, {"event_type": "SyntheticEcho"})
        self.assertContains(response, "Choose an event type from the list.", status_code=400)
        self.assertNotContains(response, "SyntheticEcho", status_code=400)

    def test_report_dates_are_bounded_before_sql(self):
        for value in ("9999-12-31", "1999-12-31"):
            with self.subTest(value=value):
                response = self.client.post(self.billing_url, {"from_date": "2026-12-01", "to_date": value})
                self.assertContains(response, "Enter a date from 2000 to 2099.", status_code=400)
        self.billing.assert_not_called()

    def test_staff_home_sends_billing_and_manager_to_reports(self):
        for role in (Role.BILLING, Role.PRACTICE_MANAGER):
            with self.subTest(role=role):
                self.actor.role_code = role
                self.assertRedirects(self.client.get("/"), self.index, fetch_redirect_response=False)
