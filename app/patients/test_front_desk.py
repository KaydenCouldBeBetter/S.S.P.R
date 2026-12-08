from datetime import date, datetime
from unittest.mock import Mock, patch

import mssql_python
import pyodbc
from django.contrib.auth.models import AnonymousUser
from django.db.backends.utils import CursorWrapper
from django.db.utils import DatabaseErrorWrapper
from django.test import SimpleTestCase
from django.utils.connection import ConnectionDoesNotExist
from django.utils.functional import SimpleLazyObject

from accounts.models import Role, StaffUser
from patients import front_desk as desk

_PATIENT_COLUMNS = (
    "PatientId", "MRN", "FirstName", "MiddleName", "LastName", "DateOfBirth",
    "SexAtBirth", "AddressLine1", "AddressLine2", "City", "StateCode",
    "PostalCode", "Phone", "IsActive", "InactiveReason", "RowVer",
)
_VERSION = b"\x00\x01\x02\x03\x00\x05\x06\x07"
_CONTACT = {
    "patient_id": 19,
    "row_version": _VERSION,
    "first_name": "Example",
    "last_name": "Sample",
    "middle_name": None,
    "address_line1": "4 Example Road",
    "city": "Testville",
    "state_code": "NY",
    "postal_code": "00000",
    "phone": "2025550101",
}
_PLAN = {
    "patient_id": 19,
    "payer_id": 20,
    "member_id": "SYN'001",
    "subscriber_relationship": "Self",
    "coverage_rank": 1,
    "effective_date": date(2026, 1, 1),
}


class FrontDeskTests(SimpleTestCase):
    def setUp(self):
        self.actor = StaffUser(pk=7, role_code=Role.FRONT_DESK)
        self.cursor = Mock(description=None)
        self.connection = Mock(in_atomic_block=False, execute_wrappers=[], Database=pyodbc)
        self.connection.get_autocommit.return_value = True
        self.connection.wrap_database_errors = DatabaseErrorWrapper(self.connection)
        self.connection.cursor.return_value = CursorWrapper(self.cursor, self.connection)
        self.connections = self.enterContext(patch("patients.front_desk.connections"))
        self.connections.__getitem__.return_value = self.connection

    def set_results(self, *sets):
        pending = iter(sets)

        def nextset():
            result = next(pending, None)
            if result is None:
                return None
            columns, rows = result
            self.cursor.description = [(name,) for name in columns] if columns else None
            self.cursor.fetchall.return_value = rows
            return True

        self.cursor.description = None
        nextset()
        self.cursor.nextset.side_effect = nextset

    def assert_call(self, procedure, parameters):
        self.connections.__getitem__.assert_called_with("rt_frontdesk")
        sql, args = self.cursor.execute.call_args.args
        self.assertIn("EXEC api.usp_" + procedure, sql)
        self.assertEqual(sql.count("%s"), len(parameters))
        self.assertEqual(args, parameters)
        return sql

    def sql_error(self, number):
        return pyodbc.ProgrammingError(
            "42000", f"[42000] [SQL Server] private diagnostic ({number}) (SQLExecDirectW)"
        )

    def test_patient_read_projects_contact_values_and_normalizes_binary_version(self):
        row = (
            19, "SYN-MRN", "Example", None, "Sample", date(1980, 1, 1), "U",
            "4 Example Road", None, "Testville", "NY", "00000", "2025550101",
            True, "Synthetic reason", bytearray(_VERSION),
        )
        self.set_results((None, []), (_PATIENT_COLUMNS, [row]), (None, []))
        output = desk.get_patient(SimpleLazyObject(lambda: self.actor), patient_id=19)
        self.assert_call("Patient_Get", (7, 19))
        self.assertEqual(output, {
            "PatientId": 19, "FirstName": "Example", "MiddleName": None, "LastName": "Sample",
            "DateOfBirth": date(1980, 1, 1), "AddressLine1": "4 Example Road", "AddressLine2": None,
            "City": "Testville", "StateCode": "NY", "PostalCode": "00000", "Phone": "2025550101",
            "IsActive": True, "RowVer": _VERSION,
        })
        self.assertIs(type(output["RowVer"]), bytes)
        self.assertEqual(self.cursor.nextset.call_count, 3)
        self.cursor.close.assert_called_once_with()

    def test_contact_save_binds_the_exact_binary_version_and_drains_without_rows(self):
        contact = _CONTACT | {
            "first_name": "𐐀" * 25,
            "middle_name": "Example",
            "address_line2": "Apt 3",
            "postal_code": "00000-0000",
            "change_reason": "Synthetic test correction",
        }
        self.set_results((None, []), (None, []))
        self.assertIsNone(desk.update_contact(self.actor, **contact))
        self.assert_call("Patient_UpdateContact", (
            7, 19, _VERSION, "𐐀" * 25, "Sample", "4 Example Road", "Testville", "NY",
            "00000-0000", "2025550101", "Example", "Apt 3", "Synthetic test correction",
        ))
        self.assertEqual(self.cursor.nextset.call_count, 2)
        self.cursor.fetchall.assert_not_called()

    def test_payer_insurance_and_provider_lists_preserve_columns_and_order(self):
        for procedure, method, kwargs, params, columns, rows in (
            ("Payer_List", desk.list_payers, {}, (7,), ("PayerId", "PayerName", "PayerType"),
             [(20, "Example Health Plan", "Commercial"), (22, "Sample Health Plan", "Commercial")]),
            ("Insurance_List", desk.list_insurance, {"patient_id": 19}, (7, 19),
             ("InsuranceId", "PayerId", "PayerName", "MemberId", "GroupNumber",
              "SubscriberRelationship", "CoverageRank", "EffectiveDate", "EndDate", "IsActive"),
             [(31, 20, "Example Health Plan", "SYN001", None, "Self", 1, date(2026, 1, 1), None, True)]),
            ("Provider_List", desk.list_providers, {}, (7,),
             ("StaffUserId", "FirstName", "LastName", "Credentials"),
             [(23, "Example", "Provider", "MD")]),
        ):
            with self.subTest(procedure=procedure):
                self.set_results((columns, rows))
                self.assertEqual(
                    method(self.actor, **kwargs), [dict(zip(columns, row)) for row in rows],
                )
                self.assert_call(procedure, params)
                self.set_results((columns, []))
                self.assertEqual(method(self.actor, **kwargs), [])

    def test_insurance_output_binds_create_and_patient_scoped_update(self):
        for extra, group, insurance_id, end, active, reason in (
            ({}, None, None, None, True, None),
            ({"insurance_id": 31, "group_number": "SYN-GRP", "end_date": date(2026, 12, 31),
              "is_active": False, "change_reason": "Synthetic test correction"},
             "SYN-GRP", 31, date(2026, 12, 31), False, "Synthetic test correction"),
        ):
            with self.subTest(insurance_id=insurance_id):
                self.set_results((("SavedInsuranceId",), [(31,)]))
                self.assertEqual(desk.save_insurance(self.actor, **(_PLAN | extra)), 31)
                sql = self.assert_call("Insurance_Save", (
                    "SYN'001", group, 7, 19, 20, "Self", 1, date(2026, 1, 1),
                    insurance_id, end, active, reason,
                ))
                self.assertIn("@PatientId = %s", sql)
                self.assertIn("@InsuranceId = %s", sql)
                self.assertIn("@SavedInsuranceId = @saved OUTPUT", sql)
                self.assertNotIn("SYN'001", sql)

    def test_check_in_binds_ids_and_returns_only_the_encounter_output(self):
        self.set_results((None, []), (("NewEncounterId",), [(32,)]), (None, []))
        self.assertEqual(desk.check_in(self.actor, patient_id=19, provider_staff_user_id=23), 32)
        sql = self.assert_call("Encounter_CheckIn", (7, 19, 23))
        self.assertIn("@NewEncounterId = @new OUTPUT", sql)
        self.assertEqual(self.cursor.nextset.call_count, 3)

    def test_all_entry_points_require_an_active_front_desk_staff_actor(self):
        calls = (
            (desk.get_patient, {"patient_id": 19}),
            (desk.correct_identity, {"patient_id": 19, "row_version": b"12345678", "change_reason": "PhotoId"}),
            (desk.cancel_check_in, {"patient_id": 19, "encounter_id": 24, "change_reason": "PatientLeft"}),
            (desk.list_cancellable_check_ins, {"patient_id": 19}),
            (desk.update_contact, _CONTACT),
            (desk.list_payers, {}),
            (desk.list_insurance, {"patient_id": 19}),
            (desk.save_insurance, _PLAN),
            (desk.list_providers, {}),
            (desk.check_in, {"patient_id": 19, "provider_staff_user_id": 23}),
        )
        actors = (
            (AnonymousUser(), desk.FrontDeskDenied),
            (StaffUser(role_code=Role.FRONT_DESK), desk.FrontDeskDenied),
            (StaffUser(pk=7, role_code=Role.FRONT_DESK, is_active=False), desk.FrontDeskDenied),
            *((StaffUser(pk=7, role_code=role), desk.FrontDeskRoleDenied)
              for role in Role if role != Role.FRONT_DESK),
        )
        for method, kwargs in calls:
            for actor, expected in actors:
                with self.subTest(operation=method.__name__, role=getattr(actor, "role_code", None)):
                    with self.assertRaises(expected) as caught:
                        method(actor, **kwargs)
                    self.assertIs(type(caught.exception), expected)
        self.connections.__getitem__.assert_not_called()

    def test_web_denial_audit_uses_default_alias_and_a_fixed_operation(self):
        actor = StaffUser(pk=7, role_code=Role.BILLING)
        self.set_results((None, []), (None, []))
        desk.audit_web_role_denial(actor, desk.FrontDeskOperation.CHECK_IN)
        self.connections.__getitem__.assert_called_once_with("default")
        sql, args = self.cursor.execute.call_args.args
        self.assertIn("EXEC audit.usp_LogSecurityEvent", sql)
        self.assertEqual(args, ("AccessDenied", "Denied", 7, "FrontDesk_CheckIn"))
        self.assertEqual(self.cursor.nextset.call_count, 2)

    def test_web_denial_audit_failure_does_not_expose_the_driver_error(self):
        actor = StaffUser(pk=7, role_code=Role.BILLING)
        self.cursor.execute.side_effect = self.sql_error(229)
        with self.assertRaises(desk.FrontDeskUnavailable) as caught:
            desk.audit_web_role_denial(actor, desk.FrontDeskOperation.CHECK_IN)
        self.assertIsNone(caught.exception.__context__)
        self.assertNotIn("private diagnostic", str(caught.exception))

    def test_refuses_caller_transactions_before_opening_a_cursor(self):
        for in_atomic, autocommit in ((True, True), (False, False)):
            with self.subTest(in_atomic=in_atomic, autocommit=autocommit):
                self.connection.in_atomic_block = in_atomic
                self.connection.get_autocommit.return_value = autocommit
                with self.assertRaises(desk.FrontDeskUnavailable):
                    desk.update_contact(self.actor, **_CONTACT)
        self.connection.cursor.assert_not_called()
        self.connection.set_autocommit.assert_not_called()
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_not_called()

    def test_rejects_bad_ids_contact_and_coverage_before_opening_database(self):
        for field, value in (
            ("patient_id", 2_147_483_648), ("row_version", bytes(7)), ("row_version", "00000000"),
            ("first_name", "𐐀" * 26), ("last_name", "\ud800"), ("address_line1", " "),
            ("address_line2", "a" * 101), ("city", ""), ("state_code", "ny"),
            ("postal_code", "00000-000"), ("phone", "２０２５５５０１０１"), ("change_reason", "a" * 201),
        ):
            with self.subTest(field=field):
                with self.assertRaises(desk.FrontDeskInvalid):
                    desk.update_contact(self.actor, **(_CONTACT | {field: value}))
        for field, value in (
            ("patient_id", False), ("payer_id", 0), ("insurance_id", "31"),
            ("member_id", ""), ("member_id", "x" * 31), ("group_number", "x\0"),
            ("subscriber_relationship", "OtherPatient"), ("subscriber_relationship", "self"),
            ("subscriber_relationship", "Self "), ("coverage_rank", True),
            ("coverage_rank", 3), ("effective_date", datetime(2026, 1, 1)),
            ("end_date", date(2025, 12, 31)), ("is_active", 1),
        ):
            with self.subTest(field=field):
                with self.assertRaises(desk.FrontDeskInvalid):
                    desk.save_insurance(self.actor, **(_PLAN | {field: value}))
        with self.assertRaises(desk.FrontDeskInvalid):
            desk.check_in(self.actor, patient_id=19, provider_staff_user_id=-1)
        self.connections.__getitem__.assert_not_called()

    def test_translates_native_errors_without_retaining_driver_diagnostics(self):
        check_in = {"patient_id": 19, "provider_staff_user_id": 23}
        for number, method, kwargs, expected, text in (
            (229, desk.get_patient, {"patient_id": 19}, desk.FrontDeskDenied, "access"),
            (50001, desk.list_payers, {}, desk.FrontDeskDenied, "access"),
            (50002, desk.list_providers, {}, desk.FrontDeskUnavailable, "unavailable"),
            (50003, desk.save_insurance, _PLAN | {"insurance_id": 31}, desk.FrontDeskNotFound, "found"),
            (50004, desk.update_contact, _CONTACT, desk.FrontDeskStale, "Reload"),
            (50005, desk.save_insurance, _PLAN, desk.FrontDeskConflict, "coverage rank"),
            (50005, desk.check_in, check_in, desk.FrontDeskConflict, "inactive or already"),
            (50006, desk.check_in, check_in, desk.FrontDeskInvalid, "active provider"),
            (50006, desk.save_insurance, _PLAN, desk.FrontDeskInvalid, "coverage details"),
            (2627, desk.save_insurance, _PLAN, desk.FrontDeskUnavailable, "unavailable"),
        ):
            with self.subTest(number=number, operation=method.__name__):
                self.cursor.execute.side_effect = self.sql_error(number)
                with self.assertRaises(expected) as caught:
                    method(self.actor, **kwargs)
                self.assertIs(type(caught.exception), expected)
                self.assertIn(text, str(caught.exception))
                self.assertNotIn("private diagnostic", str(caught.exception))
                self.assertIsNone(caught.exception.__context__)

    def test_discards_output_and_contact_save_success_on_late_driver_error(self):
        self.connection.Database = mssql_python
        for method, kwargs, columns, rows in (
            (desk.save_insurance, _PLAN, ("SavedInsuranceId",), [(31,)]),
            (desk.update_contact, _CONTACT, None, []),
        ):
            with self.subTest(operation=method.__name__):
                self.cursor.close.reset_mock()
                self.set_results((columns, rows))
                self.cursor.nextset.side_effect = mssql_python.ProgrammingError(
                    "private diagnostic", "", sqlstate="42000", native_error=50001,
                )
                with self.assertRaises(desk.FrontDeskDenied) as caught:
                    method(self.actor, **kwargs)
                self.assertIsNone(caught.exception.__context__)
                self.cursor.close.assert_called_once_with()

    def test_drains_and_rejects_unexpected_result_sets(self):
        self.set_results((("Unexpected",), [(1,)]), (("NewEncounterId",), [(32,)]))
        with self.assertRaises(desk.FrontDeskUnavailable):
            desk.check_in(self.actor, patient_id=19, provider_staff_user_id=23)
        self.assertEqual(self.cursor.fetchall.call_count, 2)
        self.assertEqual(self.cursor.nextset.call_count, 2)
        self.set_results((("Unexpected",), [(1,)]))
        with self.assertRaises(desk.FrontDeskUnavailable):
            desk.update_contact(self.actor, **_CONTACT)

    def test_missing_malformed_and_mismatched_outputs_are_unavailable(self):
        for rows in ([], [(None,)], [(False,)], [(0,)], [(31,), (31,)], [(32,)], [(31, "extra")]):
            with self.subTest(rows=rows):
                self.set_results((("SavedInsuranceId",), rows))
                with self.assertRaises(desk.FrontDeskUnavailable):
                    desk.save_insurance(self.actor, **(_PLAN | {"insurance_id": 31}))

    def test_missing_connection_is_unavailable_without_exposing_settings(self):
        self.connections.__getitem__.side_effect = ConnectionDoesNotExist("private diagnostic")
        with self.assertRaises(desk.FrontDeskUnavailable) as caught:
            desk.list_payers(self.actor)
        self.assertNotIn("private diagnostic", str(caught.exception))
        self.assertIsNone(caught.exception.__context__)

    def test_identity_correction_binds_the_version_and_optional_identity_fields(self):
        self.set_results((None, []), (None, []))
        desk.correct_identity(
            self.actor, patient_id=19, row_version=b"12345678", change_reason="PhotoId", sex_at_birth="X",
        )
        self.assert_call("Patient_CorrectIdentity", (7, 19, b"12345678", "PhotoId", None, "X"))
        self.assertEqual(self.cursor.nextset.call_count, 2)

    def test_cancel_check_in_binds_patient_and_encounter_scope(self):
        self.set_results((None, []))
        desk.cancel_check_in(self.actor, patient_id=19, encounter_id=23, change_reason="PatientLeft")
        self.assert_call("Encounter_CancelCheckIn", (7, 19, 23, "PatientLeft"))

    def test_corrections_reject_unapproved_reasons_before_sql(self):
        with self.assertRaises(desk.FrontDeskInvalid):
            desk.correct_identity(
                self.actor, patient_id=19, row_version=b"12345678", change_reason="Free text", sex_at_birth="X",
            )
        with self.assertRaises(desk.FrontDeskInvalid):
            desk.cancel_check_in(self.actor, patient_id=19, encounter_id=23, change_reason="PatientLeft ")
        self.connections.__getitem__.assert_not_called()
