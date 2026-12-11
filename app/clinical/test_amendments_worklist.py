"""Check service contracts and normal Django routes with synthetic records.

Enke might ask what the posted chart link reveals. The response redirects to a
session handle, and an unauthenticated or refused request never runs the queue.
"""

from datetime import date, datetime
from unittest.mock import patch

from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from accounts.models import Role, StaffUser
from patients.test_search import without_database_mfa_gate

from . import amendment_views, amendments, chart, chart_actions, patient_workspace, visit_notes, vitals, worklist

_TODAY = date(2026, 12, 8)
_AT = datetime(2026, 12, 8, 9, 12)
_PATIENT = {
    "PatientId": 42, "MRN": "EX42", "FirstName": "Synthetic", "MiddleName": None, "LastName": "Fixture",
    "DateOfBirth": date(1990, 12, 9), "SexAtBirth": "U",
}
_FORM = {
    "requested_on": "2026-12-07", "requested_by": "Synthetic requester", "target_description": "Assessment",
    "amendment_text": "Synthetic correction", "decision": "Accepted", "denial_reason": "", "receipt": "opaque-receipt",
}


class AmendmentWorklistContracts(SimpleTestCase):
    def test_write_binds_validated_fields_and_reads_the_output_id(self):
        actor = StaffUser(pk=5, role_code=Role.PROVIDER)
        with patch.object(chart_actions, "_call", return_value=[(9,)]) as call:
            result = amendments.record_amendment(
                actor, patient_id=42, encounter_id=7, requested_on=_TODAY, requested_by=" Synthetic requester ",
                target_description="Assessment", amendment_text="Synthetic correction", decision="Accepted",
            )
        self.assertEqual(result, 9)
        alias, sql, parameters = call.call_args.args
        self.assertEqual(alias, "rt_provider")
        self.assertIn("usp_Amendment_Record", sql)
        self.assertEqual(parameters, (5, 42, 7, _TODAY, "Synthetic requester", "Assessment",
                                      "Synthetic correction", "Accepted", None))
        self.assertEqual(call.call_args.kwargs["expected_columns"], ("NewAmendmentId",))

    def test_rejects_invalid_values_before_connecting(self):
        actor = StaffUser(pk=5, role_code=Role.PROVIDER)
        args = dict(patient_id=42, requested_on=_TODAY, requested_by="Synthetic requester",
                    target_description="Assessment", amendment_text="Synthetic correction", decision="Accepted")
        with patch.object(amendments, "saved_id") as saved:
            for changes in ({"encounter_id": True}, {"requested_on": _AT}, {"amendment_text": " "},
                            {"requested_by": "🧪" * 51}, {"decision": "Denied"}, {"decision": "Pending"},
                            {"decision": "Denied", "denial_reason": "Synthetic free text"},
                            {"denial_reason": "AccurateAndComplete"}):
                with self.subTest(fields=tuple(changes)), self.assertRaises(vitals.VitalsInvalid):
                    amendments.record_amendment(actor, **(args | changes))
            saved.assert_not_called()

    def test_manager_uses_its_own_amendment_list_grant(self):
        actor = StaffUser(pk=5, role_code=Role.PRACTICE_MANAGER)
        row = (9, None, _TODAY, "Requester", "Target", "Correction", "Denied", "AccurateAndComplete", _AT, "Provider")
        with patch.object(chart_actions, "_read_result_sets", return_value=[(amendments._COLUMNS, [row])]) as read:
            self.assertEqual(amendments.list_amendments(actor, 42)[0]["DenialLabel"],
                             "The existing record is accurate and complete")
            self.assertEqual(read.call_args.args[0], "rt_manager")

    def test_queue_contract_keeps_the_date_when_empty_and_rejects_extra_columns(self):
        actor = StaffUser(pk=5, role_code=Role.PROVIDER)
        with patch.object(chart_actions, "_read_result_sets") as read:
            read.return_value = [(("PracticeDate",), [(_TODAY,)]), (worklist._COLUMNS, [])]
            self.assertEqual(worklist.list_today(actor, mine_only=True), (_TODAY, []))
            alias, sql, params = read.call_args.args
            self.assertEqual(alias, "rt_provider")
            self.assertIn("@MineOnly", sql)
            self.assertNotIn("@Provider", sql)
            self.assertEqual(params, (5, True))
            read.return_value[1] = ((*worklist._COLUMNS, "ChiefComplaint"), [])
            with self.assertRaises(vitals.VitalsUnavailable):
                worklist.list_today(actor)

    def test_an_ma_cannot_list_amendments_or_filter_today_by_provider(self):
        actor = StaffUser(pk=5, role_code=Role.MEDICAL_ASSISTANT)
        with patch.object(chart_actions, "_read_result_sets") as read:
            with self.assertRaises(vitals.VitalsDenied):
                amendments.list_amendments(actor, 42)
            with self.assertRaises(vitals.VitalsDenied):
                worklist.list_today(actor, mine_only=True)
            read.assert_not_called()


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache",
                   SESSION_SERIALIZER="django.contrib.sessions.serializers.JSONSerializer")
@without_database_mfa_gate
class AmendmentWorklistViews(SimpleTestCase):
    def setUp(self):
        self.actor = StaffUser(pk=5, username="synthetic_staff", role_code=Role.PROVIDER)
        self.enterContext(patch("django.contrib.auth.get_user", return_value=self.actor))
        self.deny = self.enterContext(patch.object(chart_actions, "_call"))
        self.client = Client(enforce_csrf_checks=True)

    def open_chart(self, client):
        token = client.cookies["csrftoken"].value
        response = client.post(reverse("patients:open_chart"), {"patient_id": 42, "csrfmiddlewaretoken": token})
        self.assertEqual(response.status_code, 302)
        return response.url.rstrip("/").rsplit("/", 1)[-1]

    def select_visit(self, handle):
        session = self.client.session
        session["visit_note_encounters"] = {"patient": handle, "encounters": {"opaque-visit": 7}}
        session.save()
        return [handle, "opaque-visit"]

    def stub_chart(self):
        return self.enterContext(patch.object(chart, "read_chart", return_value={"patient": [_PATIENT], "allergies": []}))

    def test_queue_renders_practice_time_signed_row_and_post_opens_opaque_chart(self):
        row = _PATIENT | {"CheckInLocal": _AT, "Age": 35, "Status": "Signed", "MinutesWaiting": None,
                          "ProviderName": "Synthetic Provider"}
        with patch.object(worklist, "list_today", return_value=(_TODAY, [row])) as read:
            response = self.client.get(reverse("patients:today"), {"scope": "mine"})
        self.assertContains(response, "Tuesday, Dec 8, 2026")
        self.assertContains(response, "9:12 AM")
        self.assertContains(response, 'class="signed-visit"')
        self.assertContains(response, ">My visits<")
        self.assertContains(response, 'name="patient_id" value="42"')
        self.assertIn("no-store", response.headers["Cache-Control"])
        read.assert_called_once_with(self.actor, mine_only=True)
        handle = self.open_chart(self.client)
        self.assertNotEqual(handle, "42")
        self.assertNotIn("EX42", handle)
        self.assertEqual(patient_workspace.selected_patient(self.client.session, handle), 42)

    def test_today_denies_and_audits_wrong_roles_and_non_provider_mine(self):
        with patch.object(worklist, "list_today") as read:
            for role, scope in ((Role.FRONT_DESK, "all"), (Role.BILLING, "all"), (Role.NURSE, "mine")):
                with self.subTest(role=role, scope=scope):
                    self.actor.role_code = role
                    self.deny.reset_mock()
                    result = self.client.get(reverse("patients:today"), {"scope": scope})
                    self.assertEqual(result.status_code, 403)
                    self.assertIn("no-store", result.headers["Cache-Control"])
                    self.assertEqual(self.deny.call_args.args[2], (self.actor.pk, "Worklist_List"))
            read.assert_not_called()

    def test_nurse_and_ma_see_today_without_provider_control(self):
        with patch.object(worklist, "list_today", return_value=(_TODAY, [])):
            for role in (Role.NURSE, Role.MEDICAL_ASSISTANT):
                self.actor.role_code = role
                response = self.client.get(reverse("patients:today"))
                self.assertContains(response, "No patients checked in yet")
                self.assertNotContains(response, ">My visits<")

    def test_provider_records_amendment_using_scoped_visit_and_single_use_receipt(self):
        self.stub_chart()
        self.client.get(reverse("patients:search"))
        args = self.select_visit(self.open_chart(self.client))
        url = reverse("patients:visit_amendment", args=args)
        visit = {"CheckInAt": _AT, "PatientId": 42}
        self.enterContext(patch.object(visit_notes, "read_encounter", return_value=visit))
        issue = self.enterContext(patch.object(amendment_views, "issue_confirmation", return_value="opaque-receipt"))
        claim = self.enterContext(patch.object(amendment_views, "claim_confirmation", side_effect=[True, False]))
        save = self.enterContext(patch.object(amendments, "record_amendment", return_value=9))

        self.assertContains(self.client.get(url), "Record a patient-requested amendment")
        receipt_data = issue.call_args.args[2]
        self.assertEqual(receipt_data["encounter"], 7)
        self.assertEqual(receipt_data["patient"], 42)
        self.assertEqual(self.client.post(url, _FORM).status_code, 403)
        submission = _FORM | {"csrfmiddlewaretoken": self.client.cookies["csrftoken"].value}
        self.assertContains(self.client.post(url, submission | {"decision": "Denied"}),
                            "Choose a denial ground", status_code=400)
        claim.assert_not_called()
        response = self.client.post(url, submission | {"encounter_id": 88, "patient_id": 101})
        self.assertRedirects(response, reverse("patients:visit_note", args=args), fetch_redirect_response=False)
        self.assertEqual(save.call_args.kwargs["encounter_id"], 7)
        self.assertEqual(save.call_args.kwargs["patient_id"], 42)
        self.assertEqual(self.client.post(url, submission).status_code, 409)
        save.assert_called_once()

    def test_nurse_reads_original_with_only_its_linked_amendments(self):
        self.actor.role_code = Role.NURSE
        self.stub_chart()
        self.client.get(reverse("patients:search"))
        args = self.select_visit(self.open_chart(self.client))
        note = {"ProviderStaffUserId": 9, "Status": "Signed", "CheckInAt": _AT, "SignedAt": _AT,
                "NoteText": "Synthetic original note"}
        self.enterContext(patch.object(visit_notes, "read_visit", return_value=({}, note, [], [])))
        self.enterContext(patch("clinical.intake.get_intake", return_value={}))
        entry = {"EncounterId": 7, "Decision": "Accepted", "AmendmentText": "Synthetic linked correction",
                 "RequestedOn": _TODAY, "RequestedBy": "Synthetic requester", "TargetDescription": "Assessment",
                 "RecordedAtUtc": _AT, "RecordedBy": "Synthetic Provider"}
        self.enterContext(patch.object(amendments, "list_amendments", return_value=[
            entry, entry | {"EncounterId": 6, "AmendmentText": "Synthetic unrelated correction"},
        ]))
        response = self.client.get(reverse("patients:visit_note", args=args))
        self.assertContains(response, "Synthetic original note")
        self.assertContains(response, "Synthetic linked correction")
        self.assertContains(response, "Synthetic requester")
        self.assertNotContains(response, "Synthetic unrelated correction")
        self.assertNotContains(response, "Record amendment")
        self.assertEqual(self.client.get(reverse("patients:visit_amendment", args=args)).status_code, 403)
        self.assertEqual(self.deny.call_args.args[2], (self.actor.pk, "Amendment"))

    def test_chart_wide_list_and_tampered_choice_error(self):
        self.stub_chart()
        self.client.get(reverse("patients:search"))
        handle = self.open_chart(self.client)
        url = reverse("patients:chart_amendments", args=[handle])
        entry = {"EncounterId": None, "Decision": "Denied", "AmendmentText": "Synthetic chart-wide request",
                 "DenialLabel": "The existing record is accurate and complete"}
        self.enterContext(patch.object(amendments, "list_amendments", return_value=[
            entry, entry | {"EncounterId": 7, "AmendmentText": "Synthetic visit-only request"},
        ]))
        self.enterContext(patch.object(amendment_views, "issue_confirmation", return_value="opaque-receipt"))
        self.assertContains(self.client.get(url), "The existing record is accurate and complete")
        submission = _FORM | {"csrfmiddlewaretoken": self.client.cookies["csrftoken"].value,
                              "decision": "Denied", "denial_reason": "Synthetic injected value"}
        response = self.client.post(url, submission)
        self.assertContains(response, "Choose a listed denial ground", status_code=400)
        self.assertNotContains(response, "Synthetic injected value", status_code=400)
        self.actor.role_code = Role.NURSE
        response = self.client.get(url)
        self.assertContains(response, "Synthetic chart-wide request")
        self.assertContains(response, "Synthetic visit-only request")
        self.assertContains(response, "About a visit; open it from Visits")
        self.assertNotContains(response, "Save amendment")
        self.assertEqual(self.client.post(url, submission).status_code, 403)
        self.assertEqual(self.deny.call_args.args[2], (self.actor.pk, "Amendment"))

    def test_reopening_a_visit_reuses_its_token_so_others_are_not_pushed_out(self):
        self.client.get(reverse("patients:search"))
        handle = self.open_chart(self.client)
        rows = [{"EncounterId": number} for number in range(1, 8)]
        self.enterContext(patch.object(visit_notes, "list_visits", return_value=rows))
        url = reverse("patients:visits", args=[handle])
        token = self.client.cookies["csrftoken"].value

        def open_visit(encounter_id):
            response = self.client.post(url, {"encounter_id": encounter_id, "csrfmiddlewaretoken": token})
            self.assertEqual(response.status_code, 302)
            return response.url.rstrip("/").rsplit("/", 1)[-1]

        writing = open_visit(1)
        signed = [open_visit(2) for _ in range(6)]   # "Open signed note" again and again
        self.assertEqual(len(set(signed)), 1)
        encounters = self.client.session["visit_note_encounters"]["encounters"]
        self.assertEqual(encounters, {writing: 1, signed[0]: 2})
