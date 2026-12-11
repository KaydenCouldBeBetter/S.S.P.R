"""US-20 emergency access: the service contract and the pages, with SQL stubbed.

The live role, expiry and ledger checks run against SQL Server in tests/check_break_glass.py.
"""

import itertools
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from accounts.models import Role, StaffUser
from clinical import break_glass, break_glass_hold, break_glass_session as state, vitals
from patients import service as patient_service
from patients.test_search import without_database_mfa_gate

SYNTHETIC_REASON = "Synthetic: unresponsive patient, no other chart open"
_PATIENT = (42, "EX42", "Example", None, "Emergency", date(1970, 1, 2), "F", "2025550123")
_ROWS = {
    "problems": [(1, "I10", "Essential hypertension", "Synthetic comment", date(2020, 1, 2))],
    "medications": [(2, "Lisinopril", Decimal("10.0000"), "mg", "PO", "Daily", date(2021, 1, 2), None, None)],
    "allergies": [(3, "Penicillin", "Drug", "Hives", "Severe", None)],
    "vitals": [(4, 9, datetime(2026, 12, 1, 14, 5), 130, 82, 70, Decimal("98.6"), None, None, 98, None, 0)],
    "encounters": [(9, datetime(2026, 12, 1, 14, 0), "Signed", datetime(2026, 12, 1, 15, 0),
                    "Synthetic note text", "Synthetic assessment", "Synthetic plan")],
    "addenda": [(5, 9, "Synthetic addendum", datetime(2026, 12, 2, 9, 0))],
    "diagnoses": [(9, "I10", 1, "Essential hypertension")],
    "amendments": [(6, 9, date(2026, 12, 3), "Patient", "Allergy list", "Synthetic request", "Denied",
                    "Synthetic denial", datetime(2026, 12, 3, 10, 0))],
}


def letter_handles():
    """Handles of 24 letters, so a test about digits or names in a URL can't collide with a random token."""
    counter = itertools.count()
    return lambda _size: f"{next(counter):024d}".translate(str.maketrans("0123456789", "abcdefghij"))


def chart_result(**overrides):
    rows = {"patient": [_PATIENT], **_ROWS, **overrides}
    return [(columns, rows[name]) for name, columns in break_glass._CHART_RESULT]


def chart_sections(**overrides):
    return {name: [dict(zip(columns, row)) for row in rows]
            for (name, columns), (_, rows) in zip(break_glass._CHART_RESULT, chart_result(**overrides))}


class BreakGlassServiceTests(SimpleTestCase):
    def setUp(self):
        self.read = self.enterContext(patch.object(break_glass, "_read_result_sets"))
        self.call = self.enterContext(patch.object(break_glass, "_call"))

    def test_reason_is_trimmed_and_limited_without_echoing_it(self):
        self.assertEqual(break_glass.clean_reason(f"  {SYNTHETIC_REASON}\n"), SYNTHETIC_REASON)
        for bad in ("", "   ", "urgent", " x " * 3, "é" * 401, "😀" * 201, None, 12345678901):
            with self.subTest(length=len(str(bad))):
                with self.assertRaises(vitals.VitalsInvalid) as caught:
                    break_glass.clean_reason(bad)
                self.assertNotIn(str(bad).strip() or "\0", str(caught.exception))
        self.assertEqual(len(break_glass.clean_reason("é" * 400)), 400)

    def test_start_uses_the_role_connection_and_returns_the_entry_id(self):
        for role, alias in ((Role.NURSE, "rt_nurse"), (Role.MEDICAL_ASSISTANT, "rt_ma")):
            with self.subTest(role=role):
                self.call.reset_mock()
                self.call.return_value = [(77,)]
                actor = StaffUser(pk=7, role_code=role)
                self.assertEqual(break_glass.start_access(
                    actor, patient_id=42, reason=f" {SYNTHETIC_REASON} ", client_ip="192.0.2.1"), 77)
                db_alias, sql, params = self.call.call_args.args
                self.assertEqual(db_alias, alias)
                self.assertIn("api.usp_BreakGlass_Start", sql)
                self.assertEqual(params, (7, 42, SYNTHETIC_REASON, "192.0.2.1"))
                self.assertEqual(self.call.call_args.kwargs, {"expected_columns": ("BreakGlassId",)})

    def test_other_roles_never_reach_sql(self):
        for role in (Role.PROVIDER, Role.FRONT_DESK, Role.BILLING, Role.PRACTICE_MANAGER, Role.SYSTEM_ADMIN):
            with self.subTest(role=role):
                actor = StaffUser(pk=7, role_code=role)
                with self.assertRaises(vitals.VitalsRoleDenied):
                    break_glass.start_access(actor, patient_id=42, reason=SYNTHETIC_REASON)
                with self.assertRaises(vitals.VitalsRoleDenied):
                    break_glass.read_chart(actor, patient_id=42, break_glass_id=5)
        self.call.assert_not_called()
        self.read.assert_not_called()

    def test_start_rejects_bad_input_before_sql_and_odd_results_after(self):
        actor = StaffUser(pk=7, role_code=Role.NURSE)
        for patient_id, reason in ((0, SYNTHETIC_REASON), ("42", SYNTHETIC_REASON), (42, "urgent")):
            with self.subTest(patient_id=patient_id, reason=reason):
                with self.assertRaises(vitals.VitalsInvalid):
                    break_glass.start_access(actor, patient_id=patient_id, reason=reason)
        self.call.assert_not_called()
        for result in ([], [(None,)], [(0,)], [(7,), (8,)], [(True,)], [("7",)]):
            with self.subTest(result=result):
                self.call.return_value = result
                with self.assertRaises(vitals.VitalsUnavailable):
                    break_glass.start_access(actor, patient_id=42, reason=SYNTHETIC_REASON)

    def test_read_chart_checks_all_nine_result_sets(self):
        self.read.return_value = chart_result()
        actor = StaffUser(pk=7, role_code=Role.MEDICAL_ASSISTANT)
        sections = break_glass.read_chart(actor, patient_id=42, break_glass_id=5, client_ip="192.0.2.1")
        self.assertEqual(list(sections), [name for name, _ in break_glass._CHART_RESULT])
        self.assertEqual(sections["patient"][0]["MRN"], "EX42")
        db_alias, sql, params = self.read.call_args.args
        self.assertEqual(db_alias, "rt_ma")
        self.assertIn("api.usp_BreakGlass_GetChart", sql)
        self.assertEqual(params, (7, 42, 5, "192.0.2.1"))

    def test_read_chart_fails_closed_on_any_contract_difference(self):
        actor = StaffUser(pk=7, role_code=Role.NURSE)
        good = chart_result()
        swapped = [good[0], good[2], good[1], *good[3:]]
        renamed = [(good[0][0][:-1] + ("Mobile",), good[0][1]), *good[1:]]
        short_row = [good[0], (good[1][0], [(1, "I10")]), *good[2:]]
        two_patients = chart_result(patient=[_PATIENT, _PATIENT])
        other_patient = chart_result(patient=[(43, *_PATIENT[1:])])
        no_patient = chart_result(patient=[])
        for name, result in (("missing set", good[:-1]), ("extra set", good + [(("X",), [])]),
                             ("reordered", swapped), ("renamed column", renamed), ("short row", short_row),
                             ("two patients", two_patients), ("other patient", other_patient),
                             ("no patient", no_patient)):
            with self.subTest(name):
                self.read.return_value = result
                with self.assertRaises(vitals.VitalsUnavailable):
                    break_glass.read_chart(actor, patient_id=42, break_glass_id=5)

    def test_read_chart_treats_an_unusable_entry_as_ended_without_sql(self):
        actor = StaffUser(pk=7, role_code=Role.NURSE)
        for patient_id, entry in ((42, 0), (42, None), (0, 5), (42, True)):
            with self.subTest(patient_id=patient_id, entry=entry):
                with self.assertRaises(vitals.VitalsDenied):
                    break_glass.read_chart(actor, patient_id=patient_id, break_glass_id=entry)
        self.read.assert_not_called()

    def test_denial_audit_names_only_the_page_and_the_user(self):
        break_glass.audit_denial(StaffUser(pk=7, role_code=Role.PROVIDER), "192.0.2.1")
        db_alias, sql, params = self.call.call_args.args
        self.assertEqual(db_alias, "default")
        self.assertIn("@ObjectType = 'BreakGlass'", sql)
        self.assertNotIn("@PatientId", sql)
        self.assertEqual(params, (7, "192.0.2.1"))


class SessionStateTests(SimpleTestCase):
    def test_handles_are_single_step_and_say_nothing_about_the_patient(self):
        session = {}
        state.remember_results(session, [{"PatientId": 42, "FirstName": "Example", "MiddleName": None,
                                          "LastName": "Emergency", "DateOfBirth": date(1970, 1, 2)}])
        self.assertIsNone(state.choose(session, 43))
        # A rejected choice also spends the search results, so a guess has to start over.
        self.assertIsNone(state.choose(session, 42))
        state.remember_results(session, [{"PatientId": 42, "FirstName": "Example", "MiddleName": None,
                                          "LastName": "Emergency", "DateOfBirth": date(1970, 1, 2)}])
        with patch.object(state, "token_urlsafe", side_effect=letter_handles()):
            pending = state.choose(session, 42)
        # The handle is the token generator's output; nothing about the patient is mixed into it.
        self.assertEqual(pending, "a" * 24)
        self.assertEqual(session[state.PENDING]["handle"], pending)
        self.assertEqual(session[state.PENDING]["patient_id"], 42)
        self.assertIsNone(state.active(session, pending))
        chosen = state.pending(session, pending)
        self.assertEqual(chosen["label"], "EMERGENCY, Example · DOB 01/02/1970")
        started = state.start(session, chosen, 5)
        self.assertNotEqual(started, pending)
        self.assertIsNone(state.pending(session, pending))
        self.assertIsNone(state.active(session, pending))
        self.assertEqual(state.active(session, started)["break_glass_id"], 5)
        self.assertFalse(state.end(session, pending))
        self.assertTrue(state.end(session, started))
        self.assertIsNone(state.active(session, started))

    def test_expired_and_malformed_entries_are_dropped(self):
        session = {state.CHOICES: {"issued": 0, "patients": {"1": "x"}},
                   state.PENDING: {"handle": "a", "issued": "never"}, state.ACTIVE: {"handle": "b"}}
        state.tidy(session)
        self.assertEqual(session, {})


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache",
                   SESSION_SERIALIZER="django.contrib.sessions.serializers.JSONSerializer")
@without_database_mfa_gate
class BreakGlassPageTests(SimpleTestCase):
    def setUp(self):
        self.actor = StaffUser(id=7, username="synthetic_nurse", role_code=Role.NURSE)
        self.get_user = self.enterContext(patch("django.contrib.auth.get_user", return_value=self.actor))
        self.search = self.enterContext(patch.object(patient_service, "search_patients", return_value=[{
            "PatientId": 42, "FirstName": "Example", "MiddleName": None, "LastName": "Emergency",
            "DateOfBirth": date(1970, 1, 2), "Phone": "2025550123"}]))
        self.start = self.enterContext(patch.object(break_glass, "start_access", return_value=5))
        self.read = self.enterContext(patch.object(break_glass, "read_chart", return_value=chart_sections()))
        self.deny = self.enterContext(patch.object(break_glass, "audit_denial"))
        self.enterContext(patch.object(state, "token_urlsafe", side_effect=letter_handles()))
        self.holds = {}
        self.open_hold = self.enterContext(patch.object(break_glass_hold, "open_hold", side_effect=self.fake_open))
        self.is_open = self.enterContext(patch.object(break_glass_hold, "is_open", side_effect=self.fake_is_open))
        self.close_hold = self.enterContext(patch.object(break_glass_hold, "close_hold", side_effect=self.fake_close))
        self.client = Client(enforce_csrf_checks=True)
        self.home = reverse("patients:break_glass")

    # A stand-in for the BreakGlassHold table: one row per entry, outside every session.
    def fake_open(self, break_glass_id, staff_user_id):
        for hold in self.holds.values():  # opening a hold ends every other open hold of the user
            if hold["staff"] == staff_user_id:
                hold["open"] = False
        self.holds[break_glass_id] = {"staff": staff_user_id, "open": True}

    def fake_is_open(self, break_glass_id, staff_user_id):
        hold = self.holds.get(break_glass_id)
        return bool(hold and hold["staff"] == staff_user_id and hold["open"])

    def fake_close(self, break_glass_id, staff_user_id):
        hold = self.holds.get(break_glass_id)
        was_open = self.fake_is_open(break_glass_id, staff_user_id)
        if was_open:
            hold["open"] = False
        return was_open

    def post(self, url, client=None, **data):
        client = client or self.client
        if "csrftoken" not in client.cookies:
            client.get(self.home)
        data["csrfmiddlewaretoken"] = client.cookies["csrftoken"].value
        return client.post(url, data)

    def choose(self, client=None):
        self.post(self.home, client, last_name_prefix="Emergency")
        return self.post(reverse("patients:break_glass_select"), client, patient_id=42)

    def reason_url(self, client=None):
        response = self.choose(client)
        self.assertEqual(response.status_code, 302)
        return response.url

    def started(self, client=None):
        response = self.post(self.reason_url(client), client, reason=SYNTHETIC_REASON)
        self.assertEqual(response.status_code, 302)
        return response.url

    def assert_no_work(self):
        self.search.assert_not_called()
        self.start.assert_not_called()
        self.read.assert_not_called()

    def test_signed_out_requests_redirect_to_sign_in_and_do_nothing(self):
        self.get_user.return_value = AnonymousUser()
        for url in (self.home, reverse("patients:break_glass_select"), "/patients/break-glass/abc/",
                    "/patients/break-glass/abc/chart/", "/patients/break-glass/abc/end/"):
            for method in (self.client.get, self.client.post):
                with self.subTest(url=url, method=method.__name__):
                    response = method(url)
                    self.assertEqual(response.status_code, 302)
                    self.assertTrue(response.url.startswith(reverse("account_login")))
        self.assert_no_work()
        self.deny.assert_not_called()

    def test_other_roles_get_403_and_one_audited_denial_before_csrf_or_method_checks(self):
        urls = (self.home, reverse("patients:break_glass_select"), "/patients/break-glass/abc/",
                "/patients/break-glass/abc/chart/", "/patients/break-glass/abc/end/")
        for role in (Role.PROVIDER, Role.FRONT_DESK, Role.BILLING, Role.PRACTICE_MANAGER, Role.SYSTEM_ADMIN):
            self.get_user.return_value = StaffUser(id=8, username="synthetic_other", role_code=role)
            for url in urls:
                for method in (self.client.get, self.client.post, self.client.put):
                    with self.subTest(role=role, url=url, method=method.__name__):
                        self.deny.reset_mock()
                        response = method(url)
                        self.assertEqual(response.status_code, 403)
                        # The refusal is the shell's Access denied page (spec 08 §9.7), keeping the view's sentence.
                        self.assertContains(response, "You do not have access to emergency access.", status_code=403)
                        self.assertContains(response, "You don't have access to this page", status_code=403)
                        self.assertNotContains(response, url, status_code=403)
                        self.deny.assert_called_once()
                        self.assertEqual(self.deny.call_args.args[0].role_code, role)
        self.assert_no_work()

    def test_a_failed_denial_audit_is_a_503_not_a_silent_refusal(self):
        self.get_user.return_value = StaffUser(id=8, username="synthetic_other", role_code=Role.PROVIDER)
        self.deny.side_effect = vitals.VitalsUnavailable("x")
        response = self.client.get(self.home)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"x", response.content.replace(b"Emergency access is temporarily unavailable. Try again later.", b""))

    def test_nurse_and_medical_assistant_flow_ends_to_end(self):
        for role in (Role.NURSE, Role.MEDICAL_ASSISTANT):
            with self.subTest(role=role):
                self.actor.role_code = role
                for mock in (self.search, self.start, self.read):
                    mock.reset_mock()
                client = Client(enforce_csrf_checks=True)
                search_page = client.get(self.home)
                self.assertContains(search_page, "Emergency access")
                self.assertContains(search_page, "Sign out")
                self.assertContains(search_page, 'name="csrfmiddlewaretoken"')

                results = self.post(self.home, client, last_name_prefix="Emergency")
                self.assertContains(results, "Continue to reason")
                self.assertContains(results, "Example Emergency")
                self.search.assert_called_once_with(self.actor, last_name_prefix="Emergency", date_of_birth=None, phone=None)

                response = self.post(reverse("patients:break_glass_select"), client, patient_id=42)
                reason_url = response.url
                pending = reason_url.rstrip("/").rsplit("/", 1)[-1]
                self.assertRegex(reason_url, r"^/patients/break-glass/[A-Za-z0-9_-]{24}/$")
                self.assertNotEqual(pending, "42")
                reason_page = client.get(reason_url)
                self.assertContains(reason_page, "EMERGENCY, Example · DOB 01/02/1970")
                self.assertContains(reason_page, "Start emergency access")
                self.start.assert_not_called()

                response = self.post(reason_url, client, reason=f"  {SYNTHETIC_REASON}  ")
                self.start.assert_called_once()
                self.assertEqual(self.start.call_args.args, (self.actor,))
                self.assertEqual(self.start.call_args.kwargs["patient_id"], 42)
                self.assertEqual(self.start.call_args.kwargs["reason"], SYNTHETIC_REASON)
                chart_url = response.url
                self.assertRegex(chart_url, r"^/patients/break-glass/[A-Za-z0-9_-]{24}/chart/$")
                self.assertNotIn(pending, chart_url)
                for secret in ("42", "Emergency", "Example", "Synthetic", "1970"):
                    self.assertNotIn(secret, chart_url)
                self.assertEqual(client.get(reason_url).status_code, 404)

                page = client.get(chart_url)
                self.read.assert_called_once()
                self.assertEqual(self.read.call_args.kwargs["patient_id"], 42)
                self.assertEqual(self.read.call_args.kwargs["break_glass_id"], 5)
                self.assertEqual(page.status_code, 200)
                self.assertIn("no-store", page["Cache-Control"])
                for text in ("Emergency access active", "Everything you open is recorded", "EMERGENCY, Example", "EX42", "Penicillin", "severe",
                             "Lisinopril 10 mg", "PO, Daily", "Essential hypertension", "130/82", "98.6",
                             "Synthetic note text", "Synthetic assessment", "Synthetic plan",
                             "Synthetic addendum", "Synthetic request", "End emergency access", "Sign out"):
                    self.assertContains(page, text)
                self.assertNotContains(page, "nsurance")
                client.get(chart_url)
                self.assertEqual(self.read.call_count, 2)

                ended = self.post(chart_url.replace("chart/", "end/"), client)
                ended_url = reverse("patients:break_glass_ended")
                self.assertRedirects(ended, ended_url, fetch_redirect_response=False)
                ended_page = client.get(ended_url)
                self.assertContains(ended_page, "You ended emergency access to this patient")
                self.assertContains(ended_page, "Request emergency access again")
                for secret in ("EMERGENCY", "Example", "EX42", "Penicillin"):
                    self.assertNotContains(ended_page, secret)
                # The stale tab gets the ended page too, with no patient data.
                stale = client.get(chart_url)
                self.assertContains(stale, "has ended or is no longer open", status_code=404)
                self.assertNotContains(stale, "EX42", status_code=404)

    def test_short_missing_and_long_reasons_are_refused_before_sql(self):
        url = self.reason_url()
        for reason in ("", "   ", "urgent", "é" * 401, "x" * 5000):
            with self.subTest(length=len(reason)):
                response = self.post(url, reason=reason)
                self.assertEqual(response.status_code, 400)
                self.assertContains(response, "errorlist", status_code=400)
        self.start.assert_not_called()
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_database_refusal_of_the_reason_is_a_form_error_that_keeps_the_step(self):
        url = self.reason_url()
        self.start.side_effect = vitals.VitalsInvalid("Enter valid vitals details.")
        response = self.post(url, reason=SYNTHETIC_REASON)
        self.assertContains(response, "Give a reason of at least 10 characters.", status_code=400)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_start_failures_show_no_detail(self):
        for error, status in ((vitals.VitalsDenied("secret detail"), 403), (vitals.VitalsUnavailable("secret detail"), 503),
                              (vitals.VitalsConflict("secret detail"), 503)):
            with self.subTest(error=type(error).__name__):
                url = self.reason_url()
                self.start.side_effect = error
                response = self.post(url, reason=SYNTHETIC_REASON)
                self.assertEqual(response.status_code, status)
                self.assertNotIn(b"secret", response.content)
                self.assertNotIn(SYNTHETIC_REASON.encode(), response.content)

    def test_a_patient_that_no_longer_exists_clears_the_step(self):
        url = self.reason_url()
        self.start.side_effect = vitals.VitalsNotFound("x")
        self.assertEqual(self.post(url, reason=SYNTHETIC_REASON).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_only_a_patient_from_the_latest_search_can_be_chosen_once(self):
        select = reverse("patients:break_glass_select")
        self.assertEqual(self.post(select, patient_id=42).status_code, 400)
        self.post(self.home, last_name_prefix="Emergency")
        for bad in ("43", "abc", "", "0", "99999999999"):
            self.post(self.home, last_name_prefix="Emergency")
            response = self.post(select, patient_id=bad)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.content, b"Choose a patient from the latest search results.")
        self.post(self.home, last_name_prefix="Emergency")
        self.assertEqual(self.post(select, patient_id=42).status_code, 302)
        self.assertEqual(self.post(select, patient_id=42).status_code, 400)
        self.start.assert_not_called()

    def test_a_new_search_retires_an_unfinished_choice(self):
        url = self.reason_url()
        self.post(self.home, last_name_prefix="Emergency")
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_handles_do_not_work_in_another_session_or_another_step(self):
        reason_url = self.reason_url()
        other = Client(enforce_csrf_checks=True)
        self.assertEqual(other.get(reason_url).status_code, 404)
        chart_url = self.post(reason_url, reason=SYNTHETIC_REASON).url
        self.assertEqual(other.get(chart_url).status_code, 404)
        self.assertEqual(self.post(chart_url.replace("chart/", "end/"), other).status_code, 404)
        self.assertEqual(self.client.get(chart_url.replace("/chart/", "/")).status_code, 404)
        self.assertEqual(self.client.get(chart_url.replace("/chart/", "/chart/x/")).status_code, 404)
        self.assertEqual(self.read.call_count, 0)

    def test_starting_for_another_patient_replaces_the_open_entry(self):
        self.start.side_effect = [5, 6]
        first = self.started()
        second = self.started()
        self.assertNotEqual(first, second)
        self.assertEqual(self.client.get(first).status_code, 404)
        self.assertEqual(self.client.get(second).status_code, 200)

    def test_ending_cannot_be_undone_by_a_stale_session_save(self):
        chart_url = self.started()
        # A slow request loads the session while access is still open ...
        slow = self.client.session
        self.assertIn(state.ACTIVE, slow)
        # ... the user ends access in another tab ...
        self.assertEqual(self.post(chart_url.replace("chart/", "end/")).status_code, 302)
        self.assertNotIn(state.ACTIVE, self.client.session)
        # ... and the slow request saves its older copy of the whole session back.
        slow.save()
        self.assertIn(state.ACTIVE, self.client.session, "The stale save should have restored the old slot.")
        self.read.reset_mock()
        response = self.client.get(chart_url)
        self.assert_ended_page(response)
        self.read.assert_not_called()
        self.assertNotIn(state.ACTIVE, self.client.session)

    def test_a_hold_that_belongs_to_another_user_does_not_open_the_chart(self):
        chart_url = self.started()
        self.holds[5]["staff"] = 99
        self.assertEqual(self.client.get(chart_url).status_code, 403)
        self.read.assert_not_called()

    def test_two_sessions_starting_leave_one_open_hold_whatever_each_session_knows(self):
        self.start.side_effect = [5, 6]
        other = Client(enforce_csrf_checks=True)
        first = self.started()
        second = self.started(other)
        self.assertEqual({key: hold["open"] for key, hold in self.holds.items()}, {5: False, 6: True})
        self.assertEqual(self.client.get(first).status_code, 403, "The first session's access was ended by the second start.")
        self.assertEqual(other.get(second).status_code, 200)

    def test_access_ended_while_the_chart_was_being_read_is_withheld(self):
        chart_url = self.started()
        self.is_open.side_effect = [True, False]
        response = self.client.get(chart_url)
        self.assert_ended_page(response)
        self.assertNotIn(b"Penicillin", response.content)
        self.assertEqual(self.read.call_count, 1, "The read happened and is audited; only the page is withheld.")
        self.assertNotIn(state.ACTIVE, self.client.session)

    def test_a_failed_second_hold_check_shows_no_chart(self):
        chart_url = self.started()
        self.is_open.side_effect = [True, vitals.VitalsUnavailable("secret detail")]
        response = self.client.get(chart_url)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"Penicillin", response.content)
        self.assertNotIn(b"secret", response.content)

    def test_a_failed_hold_stops_the_start_and_a_failed_close_does_not_pretend_access_ended(self):
        url = self.reason_url()
        self.open_hold.side_effect = vitals.VitalsUnavailable("secret detail")
        response = self.post(url, reason=SYNTHETIC_REASON)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"secret", response.content)
        self.assertNotIn(state.ACTIVE, self.client.session)
        self.open_hold.side_effect = self.fake_open
        chart_url = self.started()
        self.close_hold.side_effect = vitals.VitalsUnavailable("secret detail")
        response = self.post(chart_url.replace("chart/", "end/"))
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"secret", response.content)
        # The bar stays and says the access is still open (spec 08 §9.2 "Failed end").
        self.assertContains(response, "Couldn't end emergency access", status_code=503)
        self.assertContains(response, "Emergency access active", status_code=503)
        self.assertNotContains(response, "Penicillin", status_code=503)
        self.close_hold.side_effect = self.fake_close
        self.assertEqual(self.client.get(chart_url).status_code, 200, "A failed close must leave access as it was.")

    def test_a_failed_hold_check_shows_no_chart(self):
        chart_url = self.started()
        self.is_open.side_effect = vitals.VitalsUnavailable("secret detail")
        response = self.client.get(chart_url)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"secret", response.content)
        self.read.assert_not_called()

    def test_an_expired_entry_ends_access_and_hides_the_chart(self):
        chart_url = self.started()
        self.read.side_effect = vitals.VitalsDenied("x")
        response = self.client.get(chart_url)
        self.assert_ended_page(response)
        self.read.side_effect = None
        self.assertEqual(self.client.get(chart_url).status_code, 404)

    def test_chart_failures_show_no_detail(self):
        chart_url = self.started()
        for error, status in ((vitals.VitalsUnavailable("secret detail"), 503), (vitals.VitalsNotFound("secret detail"), 404),
                              (vitals.VitalsInvalid("secret detail"), 503)):
            with self.subTest(error=type(error).__name__):
                self.read.side_effect = error
                response = self.client.get(chart_url)
                self.assertEqual(response.status_code, status)
                self.assertNotIn(b"secret", response.content)
                self.assertNotIn(b"Emergency, Example", response.content)

    def test_search_errors_map_to_plain_statuses(self):
        for error, status in ((patient_service.PatientSearchDenied("x"), 403), (patient_service.PatientSearchInvalid("x"), 400),
                              (patient_service.PatientSearchUnavailable("x"), 503)):
            with self.subTest(error=type(error).__name__):
                self.search.side_effect = error
                self.assertEqual(self.post(self.home, last_name_prefix="Emergency").status_code, status)
        self.search.side_effect = None
        self.assertEqual(self.post(self.home, last_name_prefix="E").status_code, 400)

    def test_posts_need_a_csrf_token_and_a_real_origin(self):
        self.client.get(self.home)
        token = self.client.cookies["csrftoken"].value
        data = {"csrfmiddlewaretoken": token, "last_name_prefix": "Emergency"}
        self.assertEqual(self.client.post(self.home, {"last_name_prefix": "Emergency"}).status_code, 403)
        self.assertEqual(self.client.post(self.home, data, HTTP_ORIGIN="null").status_code, 403)
        self.assertEqual(self.client.post(self.home, data, HTTP_ORIGIN="http://testserver").status_code, 200)
        self.assertEqual(self.search.call_count, 1)

    def test_pages_with_forms_use_a_same_origin_referrer_policy(self):
        chart_url = self.started()
        pages = {
            "search": self.client.get(self.home),
            "reason": self.client.get(self.reason_url()),
            "chart": self.client.get(chart_url),
        }
        for name, response in pages.items():
            with self.subTest(page=name):
                body = response.content.decode()
                self.assertIn("<form", body)
                self.assertIn('<meta name="referrer" content="same-origin">', body)
                self.assertNotIn("no-referrer", body)
                self.assertNotEqual(response.get("Referrer-Policy"), "no-referrer")

    def test_the_templates_never_ask_for_no_referrer(self):
        for template in (Path(settings.BASE_DIR) / "patients/templates/patients/break_glass").glob("*.html"):
            with self.subTest(template=template.name):
                self.assertNotIn("no-referrer", template.read_text(encoding="utf-8"))

    def assert_ended_page(self, response):
        """The ended page (10d): 403, the ended copy, and nothing that identifies the patient."""
        self.assertContains(response, "Emergency access ended", status_code=403)
        self.assertContains(response, "The chart is closed.", status_code=403)
        for secret in ("EMERGENCY", "Example", "EX42", "Penicillin", "1970"):
            self.assertNotContains(response, secret, status_code=403)

    def test_an_expired_grant_shows_when_it_ended(self):
        chart_url = self.started()
        session = self.client.session
        session[state.ACTIVE]["started"] -= state.EMERGENCY_SECONDS + 60
        session.save()
        self.read.side_effect = vitals.VitalsDenied("x")
        response = self.client.get(chart_url)
        self.assert_ended_page(response)
        self.assertContains(response, "(4 hours)", status_code=403)
        self.assertContains(response, "data-local-time=", status_code=403)

    def test_the_emergency_bar_shows_the_end_time_and_the_nav_badge(self):
        chart_url = self.started()
        page = self.client.get(chart_url)
        self.assertContains(page, "data-countdown-until=")
        self.assertContains(page, "3 h 59 min")
        self.assertContains(page, 'class="badge tone-critical"')
        self.assertContains(page, "Latest vitals")
        self.assertContains(page, "Last signed note")

    def test_pages_carry_no_patient_data_in_urls_and_forms_post(self):
        chart_url = self.started()
        for response in (self.client.get(self.home), self.client.get(chart_url)):
            for target in re.findall(r'(?:href|action)="([^"]*)"', response.content.decode()):
                self.assertNotIn("?", target)
                for secret in ("Emergency", "Example", "1970", "2025550123", "EX42"):
                    self.assertNotIn(secret, target)
        for form in re.findall(r"<form[^>]*>", self.client.get(chart_url).content.decode()):
            self.assertIn('method="post"', form)

    def test_navigation_offers_the_page_only_to_nurses_and_medical_assistants(self):
        search = reverse("patients:search")
        for role, shown in ((Role.NURSE, True), (Role.MEDICAL_ASSISTANT, True), (Role.PROVIDER, False),
                            (Role.FRONT_DESK, False), (Role.BILLING, False)):
            with self.subTest(role=role):
                self.get_user.return_value = StaffUser(id=9, username="synthetic_staff", role_code=role)
                body = self.client.get(search).content.decode()
                self.assertEqual(reverse("patients:break_glass") in body, shown)


class BreakGlassHoldTests(SimpleTestCase):
    """The hold functions send one filtered query each and hide driver errors."""

    def setUp(self):
        self.manager = self.enterContext(patch("clinical.break_glass_hold.BreakGlassHold.objects"))
        self.rows = self.manager.using.return_value

    def test_each_call_is_scoped_to_the_entry_and_the_user_and_ignores_ended_holds(self):
        self.rows.filter.return_value.exists.return_value = True
        self.assertTrue(break_glass_hold.is_open(5, 7))
        self.rows.filter.assert_called_with(break_glass_id=5, staff_user_id=7, ended_at__isnull=True)
        self.rows.filter.return_value.update.return_value = 1
        self.assertTrue(break_glass_hold.close_hold(5, 7))
        self.assertEqual(self.rows.filter.return_value.update.call_args.args, ())
        self.assertIn("ended_at", self.rows.filter.return_value.update.call_args.kwargs)
        self.rows.filter.return_value.update.return_value = 0
        self.assertFalse(break_glass_hold.close_hold(5, 7))

    def test_database_errors_become_a_generic_unavailable_without_a_chain(self):
        from django.db import DatabaseError
        for call, setup in (
            (lambda: break_glass_hold.is_open(5, 7), lambda: setattr(self.rows.filter, "side_effect", DatabaseError("x"))),
            (lambda: break_glass_hold.close_hold(5, 7), lambda: setattr(self.rows.filter, "side_effect", DatabaseError("x"))),
        ):
            setup()
            with self.assertRaises(vitals.VitalsUnavailable) as caught:
                call()
            self.assertIsNone(caught.exception.__cause__)
            self.assertIsNone(caught.exception.__context__)
