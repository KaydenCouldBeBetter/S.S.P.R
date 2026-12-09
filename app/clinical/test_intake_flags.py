"""Unit coverage for the intake and flag boundaries with isolated Django requests."""

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from accounts.models import Role, StaffUser

from . import chart_views, flag_views, flags, intake, patient_workspace, rooming_views, vitals

_TOKEN = "2026-12-08T16:24:01.003"
_STAMP = datetime.fromisoformat(_TOKEN)
_PATIENT = {
    "PatientId": 13, "LastName": "Fixture", "FirstName": "Synthetic",
    "MiddleName": None, "DateOfBirth": date(1990, 1, 1), "SexAtBirth": "U", "MRN": "EX1",
}
_RECORD = {
    "EncounterId": 5, "PatientId": 13, "Status": "CheckedIn", "RowVersion": _TOKEN,
    "ChiefComplaint": "Synthetic complaint", "IntakeNotes": "Synthetic answers",
}


class IntakeServiceTests(SimpleTestCase):
    def setUp(self):
        self.ma = StaffUser(pk=7, role_code=Role.MEDICAL_ASSISTANT)
        self.call = self.enterContext(patch.object(intake, "_call"))

    def test_read_keeps_every_millisecond_and_validates_the_patient(self):
        self.call.return_value = [(5, 13, "CheckedIn", "Synthetic complaint", "Synthetic answers", _STAMP)]
        result = intake.get_intake(self.ma, patient_id=13, encounter_id=5)
        self.assertEqual(result, _RECORD)
        alias, sql, params = self.call.call_args.args
        self.assertEqual(alias, "rt_ma")
        self.assertIn("api.usp_Intake_Get", sql)
        self.assertEqual(params, (7, 5))
        with self.assertRaises(vitals.VitalsUnavailable):
            intake.get_intake(self.ma, patient_id=14, encounter_id=5)

    def test_save_binds_normalized_text_and_uses_nurse_alias(self):
        nurse = StaffUser(pk=9, role_code=Role.NURSE)
        intake.save_intake(nurse, encounter_id=5, row_version=_TOKEN, chief_complaint=" Synthetic 'chief' ",
                           intake_notes=" \n", change_reason="Synthetic clarification")
        alias, sql, params = self.call.call_args.args
        self.assertEqual(alias, "rt_nurse")
        self.assertIn("api.usp_Intake_Save", sql)
        self.assertNotIn("Synthetic", sql)
        self.assertEqual(params, (9, 5, _TOKEN, "Synthetic 'chief'", None, "Synthetic clarification"))

    def test_rejects_bad_versions_blank_complaints_and_overwide_unicode(self):
        base = {"encounter_id": 5, "row_version": _TOKEN, "chief_complaint": "Synthetic complaint"}
        for change in ({"row_version": _TOKEN[:-1]}, {"row_version": _TOKEN + "Z"},
                       {"chief_complaint": " \t"}, {"intake_notes": "🙂" * 1001}):
            with self.subTest(field=next(iter(change))), self.assertRaises(vitals.VitalsInvalid):
                intake.save_intake(self.ma, **(base | change))
        self.call.assert_not_called()

    def test_provider_is_read_only_before_selecting_a_connection(self):
        provider = StaffUser(pk=9, role_code=Role.PROVIDER)
        with self.assertRaises(vitals.VitalsRoleDenied):
            intake.save_intake(provider, encounter_id=5, row_version=_TOKEN, chief_complaint="Synthetic complaint")
        self.call.assert_not_called()


class FlagServiceTests(SimpleTestCase):
    def setUp(self):
        self.ma = StaffUser(pk=7, role_code=Role.MEDICAL_ASSISTANT)
        self.nurse = StaffUser(pk=9, role_code=Role.NURSE)
        self.call = self.enterContext(patch.object(flags, "_call"))

    def test_raise_returns_the_id_and_binds_only_parameters(self):
        self.call.return_value = [(23,)]
        saved = flags.raise_flag(self.ma, patient_id=13, encounter_id=5,
                                 flag_type="Medication", medication_id=12, note=" Synthetic 'flag' ")
        self.assertEqual(saved, 23)
        alias, sql, params = self.call.call_args.args
        self.assertEqual(alias, "rt_ma")
        self.assertIn("api.usp_Flag_Raise", sql)
        self.assertNotIn("Synthetic", sql)
        self.assertEqual(params, (7, 13, 5, "Medication", 12, None, "Synthetic 'flag'"))

    def test_rejects_bad_type_mismatched_item_and_overwide_unicode(self):
        base = {"patient_id": 13, "flag_type": "Allergy", "note": "Synthetic flag"}
        for change in ({"flag_type": "Unknown"}, {"medication_id": 1}, {"note": "🙂" * 251}, {"allergy_id": -1}):
            with self.subTest(field=next(iter(change))), self.assertRaises(vitals.VitalsInvalid):
                flags.raise_flag(self.ma, **(base | change))
        self.call.assert_not_called()

    def test_resolve_requires_role_and_a_flag_for_this_patient(self):
        with self.assertRaises(vitals.VitalsRoleDenied):
            flags.resolve_flag(self.ma, patient_id=13, flag_id=23, resolution_note="Synthetic resolution")
        self.call.assert_not_called()
        self.call.return_value = []
        with self.assertRaises(vitals.VitalsNotFound):
            flags.resolve_flag(self.nurse, patient_id=13, flag_id=23, resolution_note="Synthetic resolution")
        self.assertEqual(self.call.call_count, 1)
        self.assertEqual(self.call.call_args.args[2], (9, 13, 1))

    def test_resolve_checks_snapshot_then_calls_sql_under_the_nurse_role(self):
        row = (23, 13, 5, "Medication", 8, None, "Synthetic medication", "Synthetic flag",
               7, "Synthetic staff", _STAMP, None, None, None, None)
        self.call.side_effect = [[row], None]
        flags.resolve_flag(self.nurse, patient_id=13, flag_id=23, resolution_note="Synthetic resolution")
        alias, sql, params = self.call.call_args.args
        self.assertEqual(alias, "rt_nurse")
        self.assertIn("api.usp_Flag_Resolve", sql)
        self.assertEqual(params, (9, 23, "Synthetic resolution"))


class ClinicalWorkspaceViewTests(SimpleTestCase):
    def make_request(self, method, role, data=None):
        request = getattr(RequestFactory(), method)("/", data or {})
        request._dont_enforce_csrf_checks = True
        request.user = StaffUser(pk=7, username="synthetic_staff", role_code=role)
        request.session = {}
        request._messages = FallbackStorage(request)
        return request, patient_workspace.select_patient(request.session, 13)

    def set_up_rooming(self):
        visits = [{"EncounterId": 5, "PatientId": 13, "Status": "CheckedIn", "CheckInAt": _STAMP,
                   "ProviderName": "Synthetic provider"}]
        self.rooming_patient = self.enterContext(patch.object(vitals, "rooming_patient", return_value=(_PATIENT, visits)))
        self.enterContext(patch.object(vitals, "list_vitals", return_value=[]))
        self.enterContext(patch.object(flags, "list_flags", return_value=[]))
        self.read_intake = self.enterContext(patch.object(intake, "get_intake", return_value=_RECORD))

    def test_provider_can_read_intake_and_cannot_post_even_with_a_valid_handle(self):
        self.set_up_rooming()
        request, handle = self.make_request("get", Role.PROVIDER)
        response = rooming_views.rooming_workspace(request, handle)
        self.assertContains(response, "Synthetic answers")
        self.assertNotContains(response, "Save intake")
        self.assertIn("no-store", response["Cache-Control"])
        request, handle = self.make_request("post", Role.PROVIDER, {"action": "save_intake"})
        with patch("clinical.chart_actions._call") as audit, patch.object(intake, "save_intake") as save:
            denied = rooming_views.rooming_workspace(request, handle)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(audit.call_args.args[2], (7, "Encounter"))
        save.assert_not_called()

    def test_rooming_refuses_a_different_encounter_and_an_old_version(self):
        self.set_up_rooming()
        self.read_intake.return_value = _RECORD | {"RowVersion": "2026-12-08T16:24:01.007"}
        values = {
            "action": "save_intake", "row_version": _TOKEN,
            "chief_complaint": "My synthetic draft", "intake_notes": "My unsaved notes",
        }
        request, handle = self.make_request("post", Role.NURSE, values | {"encounter_id": 6})
        with patch("clinical.chart_actions._call") as audit, patch.object(intake, "save_intake") as save:
            denied = rooming_views.rooming_workspace(request, handle)
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(audit.call_args.args[2], (7, "Encounter"))
        save.assert_not_called()

        request, handle = self.make_request("post", Role.NURSE, values | {"encounter_id": 5})
        with patch.object(intake, "save_intake", side_effect=vitals.VitalsConflict):
            response = rooming_views.rooming_workspace(request, handle)
        for content in ("Intake changed or rooming closed", "Currently saved", "Synthetic complaint",
                        "Synthetic answers", "My synthetic draft", "My unsaved notes", "Save my changes",
                        'name="row_version" value="2026-12-08T16:24:01.007"'):
            self.assertContains(response, content, status_code=409)
        self.assertNotContains(response, "?encounter=", status_code=409)

    def test_select_intake_refuses_a_foreign_encounter_and_a_role_that_cannot_read(self):
        self.set_up_rooming()
        request, handle = self.make_request("post", Role.NURSE, {"action": "select_intake", "encounter_id": 99})
        with patch("clinical.chart_actions._call") as audit:
            denied = rooming_views.rooming_workspace(request, handle)
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(audit.call_args.args[2], (7, "Encounter"))
        self.assertNotIn("rooming_intake_encounter", request.session)
        self.read_intake.assert_not_called()

        request, handle = self.make_request("post", Role.FRONT_DESK, {"action": "select_intake", "encounter_id": 5})
        with patch("clinical.chart_actions._call") as audit:
            denied = rooming_views.rooming_workspace(request, handle)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(audit.call_args.args[2], (7, "Encounter"))
        self.read_intake.assert_not_called()

    def test_rooming_selection_stays_in_session_and_in_the_selected_chart(self):
        self.set_up_rooming()
        _, visits = self.rooming_patient.return_value
        visits.append(visits[0] | {"EncounterId": 6, "Status": "Signed"})
        self.read_intake.return_value = _RECORD | {"EncounterId": 6, "Status": "Signed", "ChiefComplaint": "Signed intake"}
        request, handle = self.make_request("post", Role.PROVIDER, {"action": "select_intake", "encounter_id": 6})
        response = rooming_views.rooming_workspace(request, handle)
        room_url = reverse("patients:rooming", args=[handle])
        self.assertRedirects(response, room_url, fetch_redirect_response=False)
        self.read_intake.assert_not_called()
        reload = RequestFactory().get(room_url)
        reload.session = request.session
        reload.user = request.user
        response = rooming_views.rooming_workspace(reload, handle)
        self.read_intake.assert_called_once_with(request.user, patient_id=13, encounter_id=6)
        self.assertContains(response, "Signed intake")
        self.assertContains(response, 'name="action" value="select_intake"')
        self.assertNotContains(response, "?encounter=")

        next_handle = patient_workspace.select_patient(reload.session, 13)
        reload.user = request.user
        self.read_intake.return_value = _RECORD
        rooming_views.rooming_workspace(reload, next_handle)
        self.read_intake.assert_called_with(request.user, patient_id=13, encounter_id=5)

    def test_conflict_after_rooming_closes_preserves_draft_without_a_save_button(self):
        self.set_up_rooming()
        self.read_intake.return_value = _RECORD | {"Status": "Signed"}
        request, handle = self.make_request("post", Role.NURSE, {
            "action": "save_intake", "row_version": _TOKEN, "encounter_id": 5,
            "chief_complaint": "<script>unsaved</script>", "intake_notes": "Unsaved notes",
        })
        with patch.object(intake, "save_intake", side_effect=vitals.VitalsConflict):
            response = rooming_views.rooming_workspace(request, handle)
        self.assertContains(response, "Synthetic answers", status_code=409)
        self.assertContains(response, "&lt;script&gt;unsaved&lt;/script&gt;", status_code=409)
        self.assertContains(response, "Unsaved notes", status_code=409)
        self.assertNotContains(response, 'value="save_intake"', status_code=409)

    def test_summary_escapes_the_flag_and_shows_resolve_only_to_eligible_roles(self):
        flag = {"FlagId": 23, "FlagType": "Medication", "Note": "<script>synthetic</script>",
                "RaisedAtUtc": _STAMP, "RaisedByName": "Synthetic staff"}
        for role in (Role.MEDICAL_ASSISTANT, Role.NURSE):
            with self.subTest(role=role):
                request, handle = self.make_request("get", role)
                with patch("clinical.chart.read_chart", return_value={"patient": [_PATIENT]}), patch.object(
                    flags, "list_flags", return_value=[flag],
                ):
                    response = chart_views.chart_workspace(request, handle)
                self.assertContains(response, "&lt;script&gt;synthetic&lt;/script&gt;")
                self.assertNotContains(response, "<script>synthetic</script>")
                self.assertIn("no-store", response["Cache-Control"])
                resolve_url = reverse("patients:resolve_flag", args=[handle])
                self.assertEqual(resolve_url.encode() in response.content, role == Role.NURSE)

    def test_ma_resolve_and_wrong_handle_are_audited_without_a_flag_read(self):
        for role, wrong_handle, expected in ((Role.MEDICAL_ASSISTANT, False, 403), (Role.NURSE, True, 404)):
            with self.subTest(role=role):
                request, handle = self.make_request("post", role, {"flag_id": 23, "resolution_note": "Synthetic note"})
                with patch("clinical.chart_actions._call") as audit, patch.object(flags, "resolve_flag") as resolve:
                    response = flag_views.resolve_flag(request, "different" if wrong_handle else handle, "patients:rooming")
                self.assertEqual(response.status_code, expected)
                self.assertEqual(audit.call_args.args[2], (7, "ReconciliationFlag"))
                resolve.assert_not_called()

    def test_flag_raise_denies_nonclinical_roles_before_reading_the_chart(self):
        for role in (Role.FRONT_DESK, Role.BILLING, Role.PRACTICE_MANAGER, Role.SYSTEM_ADMIN):
            with self.subTest(role=role):
                request, handle = self.make_request("get", role)
                with patch("clinical.chart_actions._call") as audit, patch("clinical.chart.read_chart") as read:
                    response = flag_views.raise_flag(request, handle, "patients:chart_summary")
                self.assertEqual(response.status_code, 403)
                self.assertEqual(audit.call_args.args[2], (7, "ReconciliationFlag"))
                read.assert_not_called()

    def test_raise_rejects_items_missing_or_mismatched_in_the_audited_choices(self):
        projection = {
            "patient": [_PATIENT], "allergies": [],
            "medications": [{"MedicationId": 8, "DrugName": "Synthetic medication", "DoseAmount": Decimal("10"),
                             "DoseUnit": "mg", "Route": "Oral", "Frequency": "Daily"}],
        }
        for item in ("Medication:8", "Allergy:23"):
            with self.subTest(item=item):
                request, handle = self.make_request(
                    "post", Role.MEDICAL_ASSISTANT, {"flag_type": "Allergy", "item": item, "note": "Synthetic report"},
                )
                with patch("clinical.chart.read_chart", return_value=projection), patch.object(flags, "raise_flag") as save:
                    response = flag_views.raise_flag(request, handle, "patients:chart_summary")
                self.assertEqual(response.status_code, 400)
                self.assertIn("no-store", response["Cache-Control"])
                save.assert_not_called()
