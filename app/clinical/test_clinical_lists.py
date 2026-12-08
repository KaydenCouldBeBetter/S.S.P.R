from unittest.mock import patch

from django.db import Error
from django.test import RequestFactory, SimpleTestCase

from accounts.models import Role, StaffUser

from . import chart_actions, clinical_lists, list_views, patient_workspace, vitals
from .list_forms import AllergyForm, MedicationForm


MEDICATION = {
    "drug_name": "Synthetic medication", "dose_amount": "3.125", "dose_unit": "mg",
    "route": "Oral", "frequency": "Daily", "start_date": "2020-01-02",
}


class ListContracts(SimpleTestCase):
    def test_medication_update_binds_original_version_and_prescriber(self):
        nurse = StaffUser(pk=4, role_code=Role.NURSE)
        record = {"RecordId": 8, "PrescriberStaffUserId": 10, "RowVer": b"\x55" * 8}
        form = MedicationForm({
            **MEDICATION, "status": "Active", "change_reason": "Synthetic dose change",
            "row_version": "00" * 8,
        }, record=record)
        with patch.object(clinical_lists, "saved_id", return_value=8) as save:
            self.assertEqual(clinical_lists.save_entry(nurse, 3, "medications", form), 8)
        alias, sql, params, output = save.call_args.args
        self.assertEqual(alias, "rt_nurse")
        self.assertIn("api.usp_Medication_Save", sql)
        self.assertEqual(params[:3], (4, 3, 8))
        self.assertEqual(params[-4:], (10, "Active", "Synthetic dose change", bytes(8)))
        self.assertEqual(output, "SavedMedicationId")

    def test_medication_edit_needs_both_reason_and_version(self):
        form = MedicationForm({**MEDICATION, "status": "Active"}, record={"RowVer": bytes(8)})
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), {"change_reason", "row_version"})

    def test_allergy_requires_reaction_and_approved_severity(self):
        form = AllergyForm({"allergen": "Synthetic allergen", "allergen_type": "Food", "severity": "Unknown"})
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), {"reaction", "severity"})

    def test_sql_stale_code_is_a_conflict(self):
        self.assertIsInstance(vitals._database_failure(Error("42000", "failure (50004)")), vitals.VitalsConflict)

    def test_unique_index_race_is_only_a_conflict_for_allergy_create(self):
        error = vitals._database_failure(Error("42000", "failure (2601)"))
        self.assertIsInstance(error, vitals.VitalsUnavailable)
        self.assertEqual(chart_actions.failure(error).status_code, 503)
        actor = StaffUser(pk=4, role_code=Role.NURSE)
        form = AllergyForm({
            "allergen": "Synthetic allergy", "allergen_type": "Food", "reaction": "Synthetic reaction", "severity": "Mild",
        })
        with patch.object(clinical_lists, "saved_id", side_effect=error):
            with self.assertRaises(vitals.VitalsConflict):
                clinical_lists.save_entry(actor, 3, "allergies", form)

    def test_audit_write_error_fails_closed(self):
        actor = StaffUser(pk=4, role_code=Role.MEDICAL_ASSISTANT)
        with patch.object(chart_actions, "_call", side_effect=vitals.VitalsInvalid):
            self.assertEqual(chart_actions.refuse(actor, "Medication").status_code, 503)

    def test_history_does_not_read_another_patients_record(self):
        ma = StaffUser(pk=4, role_code=Role.MEDICAL_ASSISTANT)
        with patch.object(clinical_lists, "read_list", return_value=([{"RecordId": 20}], None)):
            with patch.object(clinical_lists, "read_sections") as read:
                with self.assertRaises(vitals.VitalsNotFound):
                    clinical_lists.dose_history(ma, 3, 21)
        read.assert_not_called()

    def test_ma_write_and_wrong_handle_are_audited_before_clinical_data(self):
        for action, handle, expected_status in (("save", "valid", 403), ("history", "other", 404)):
            with self.subTest(action=action):
                request = RequestFactory().post("/", {"action": action})
                request._dont_enforce_csrf_checks = True
                request.user = StaffUser(pk=4, role_code=Role.MEDICAL_ASSISTANT)
                request.session = {}
                selected = patient_workspace.select_patient(request.session, 3)
                with patch("clinical.chart_actions._call") as audit:
                    with patch("clinical.list_views._workspace") as workspace:
                        response = list_views.clinical_list(
                            request, selected if handle == "valid" else handle, "medications",
                        )
                self.assertEqual(response.status_code, expected_status)
                self.assertEqual(audit.call_args.args[2], (4, "Medication"))
                workspace.assert_not_called()
