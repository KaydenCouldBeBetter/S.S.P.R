from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.models import Role, StaffUser

from . import problems, vitals
from .problem_forms import AddProblemForm, ResolveProblemForm


class ProblemContracts(SimpleTestCase):
    def test_add_requires_a_result_from_the_lookup(self):
        form = AddProblemForm({"diagnosis_code": "I10"}, diagnoses=[{"Code": "J45.909", "Description": "Synthetic"}])
        self.assertFalse(form.is_valid())
        self.assertIn("diagnosis_code", form.errors)

    def test_resolution_refuses_date_before_onset(self):
        form = ResolveProblemForm(
            {"row_version": "00" * 8, "resolved_date": "2024-01-01"},
            onset_date=date(2025, 1, 1),
        )
        self.assertFalse(form.is_valid())
        self.assertIn("resolved_date", form.errors)

    def test_resolution_passes_original_row_version_and_keeps_problem_fields(self):
        actor = StaffUser(pk=7, role_code=Role.PROVIDER)
        onset, resolved = date(2025, 1, 1), date(2025, 2, 2)
        form = ResolveProblemForm(
            {"row_version": "00" * 8, "resolved_date": "2025-02-02", "change_reason": "Synthetic reason"},
            onset_date=onset,
        )
        record = {"ProblemId": 3, "DiagnosisCode": "I10", "Comment": "Synthetic comment", "OnsetDate": onset}
        with patch.object(problems, "saved_id", return_value=3) as save:
            self.assertEqual(problems.save_problem(actor, 11, form, record=record), 3)
        alias, sql, params, output = save.call_args.args
        self.assertEqual((alias, output), ("rt_provider", "SavedProblemId"))
        self.assertIn("usp_Problem_Save", sql)
        self.assertEqual(params, (
            7, 11, 3, "I10", "Synthetic comment", onset, resolved, "Resolved", "Synthetic reason", bytes(8),
        ))

    def test_nurse_write_has_no_runtime_procedure_call(self):
        actor = StaffUser(pk=7, role_code=Role.NURSE)
        with patch.object(problems, "saved_id") as save:
            with self.assertRaises(vitals.VitalsRoleDenied):
                problems.save_problem(actor, 11, None)
        save.assert_not_called()
