from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.models import Role, StaffUser
from clinical import chart, vitals


class ChartContractTests(SimpleTestCase):
    def setUp(self):
        self.read = self.enterContext(patch("clinical.chart._read_result_sets"))

    def data(self, contract):
        return [(columns, [(13, "EX1", "Synthetic", None, "Chart", None, "U")] if name == "patient" else [])
                for name, columns in contract]

    def test_routes_each_role_to_its_own_contract(self):
        for role, alias, procedure, contract in (
            (Role.PROVIDER, "rt_provider", "usp_Patient_GetSummary", chart._SUMMARY_RESULT),
            (Role.NURSE, "rt_nurse", "usp_Patient_GetSummary", chart._SUMMARY_RESULT),
            (Role.MEDICAL_ASSISTANT, "rt_ma", "usp_Patient_GetRoomingView", chart._ROOMING_RESULT),
        ):
            with self.subTest(role=role):
                self.read.return_value = self.data(contract)
                sections = chart.read_chart(StaffUser(pk=7, role_code=role), patient_id=13)
                self.assertEqual(set(sections), {name for name, _ in contract})
                db_alias, sql, params = self.read.call_args.args
                self.assertEqual(db_alias, alias)
                self.assertIn(procedure, sql)
                self.assertEqual(params, (7, 13))

    def test_wrong_role_never_selects_a_connection(self):
        with self.assertRaises(vitals.VitalsRoleDenied):
            chart.read_chart(StaffUser(pk=7, role_code=Role.BILLING), patient_id=13)
        self.read.assert_not_called()

    def test_rejects_incomplete_reordered_or_misassociated_results(self):
        data = self.data(chart._SUMMARY_RESULT)
        for rows in (
            data[:-1], [data[0], data[2], data[1], *data[3:]],
            [(data[0][0], [(14, "EX1", "Synthetic", None, "Chart", None, "U")]), *data[1:]],
        ):
            with self.subTest(rowset_count=len(rows)):
                self.read.return_value = rows
                with self.assertRaises(vitals.VitalsUnavailable):
                    chart.read_chart(StaffUser(pk=7, role_code=Role.PROVIDER), patient_id=13)
