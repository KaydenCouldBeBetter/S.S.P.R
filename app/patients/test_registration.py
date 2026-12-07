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
from patients.registration import (
    DuplicatePatientMatch,
    PatientRegistrationDenied,
    PatientRegistrationInvalid,
    PatientRegistrationRoleDenied,
    PatientRegistrationUnavailable,
    RegisteredPatient,
    RegistrationMatches,
    RegistrationOverrideReason,
    audit_registration_role_denial,
    register_patient,
)
from patients.registration_forms import RegistrationOverrideForm

MATCH_COLUMNS = ("PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth", "Phone")
OUTPUT_COLUMNS = ("NewPatientId",)
DETAILS = {
    "first_name": "Synthetïc",
    "last_name": "O'Fixture",
    "date_of_birth": date(1980, 2, 12),
    "sex_at_birth": "U",
    "address_line1": "1 Example Way",
    "city": "Sample City",
    "state_code": "ZZ",
    "postal_code": "00000-0000",
    "phone": "2025550101",
}
MATCH = (19, "Example", None, "O'Fixture", date(1980, 2, 12), "2025550102")


class RegistrationTests(SimpleTestCase):
    def setUp(self):
        self.actor = StaffUser(pk=7, role_code=Role.FRONT_DESK)
        self.cursor = Mock()
        self.connection = Mock(in_atomic_block=False, execute_wrappers=[], Database=pyodbc)
        self.connection.get_autocommit.return_value = True
        self.connection.wrap_database_errors = DatabaseErrorWrapper(self.connection)
        self.connection.cursor.return_value = CursorWrapper(self.cursor, self.connection)
        self.connections = self.enterContext(patch("patients.registration.connections"))
        self.connections.__getitem__.return_value = self.connection

    def set_results(self, *sets):
        pending = iter(sets)

        def nextset():
            result = next(pending, None)
            if isinstance(result, Exception):
                raise result
            if result is None:
                return None
            columns, rows = result
            self.cursor.description = [(column,) for column in columns]
            self.cursor.fetchall.return_value = rows
            return True

        nextset()
        self.cursor.nextset.side_effect = nextset

    def test_binds_only_server_actor_and_validated_registration_fields(self):
        self.set_results(((), []), (MATCH_COLUMNS, []), (OUTPUT_COLUMNS, [(37,)]), ((), []))
        result = register_patient(
            SimpleLazyObject(lambda: self.actor), **DETAILS, middle_name="𐐀" * 25, address_line2=""
        )

        self.assertEqual(result, RegisteredPatient(37))
        self.connections.__getitem__.assert_called_once_with("rt_frontdesk")
        sql, parameters = self.cursor.execute.call_args.args
        self.assertIn("EXEC api.usp_Patient_Register", sql)
        self.assertIn("@OverrideReason = %s", sql)
        self.assertIn("@NewPatientId = @patient_id OUTPUT", sql)
        self.assertNotIn(DETAILS["last_name"], sql)
        self.assertEqual(sql.count("%s"), 13)
        self.assertEqual(parameters, (7, *DETAILS.values(), "𐐀" * 25, None, None))
        self.assertEqual(self.cursor.nextset.call_count, 4)
        self.cursor.close.assert_called_once_with()

    def test_returns_duplicate_matches_with_null_output_id(self):
        second_match = (22, "Fixture", "Q", "O'Fixture", date(1984, 1, 1), "2025550101")
        self.set_results((MATCH_COLUMNS, [MATCH, second_match]), (OUTPUT_COLUMNS, [(None,)]))
        result = register_patient(self.actor, **DETAILS)

        self.assertEqual(
            result,
            RegistrationMatches((DuplicatePatientMatch(*MATCH), DuplicatePatientMatch(*second_match))),
        )
        self.assertNotIn(MATCH[-1], repr(result.matches[0]))

    def test_rejects_untrusted_override_reason_at_the_public_boundary(self):
        for value in ("Example", "Shared household phone", "", 1):
            with self.subTest(value=value):
                with self.assertRaises(PatientRegistrationInvalid):
                    register_patient(self.actor, **DETAILS, override_reason=value)
        self.connections.__getitem__.assert_not_called()

    def test_binds_only_approved_override_reasons(self):
        for reason, expected in (
            (RegistrationOverrideReason.SHARED_HOUSEHOLD_PHONE, "Shared household phone"),
            (RegistrationOverrideReason.VERIFIED_DISTINCT_PATIENT, "Verified distinct patient"),
        ):
            with self.subTest(reason=reason):
                self.set_results((MATCH_COLUMNS, []), (OUTPUT_COLUMNS, [(37,)]))
                self.assertEqual(register_patient(self.actor, **DETAILS, override_reason=reason), RegisteredPatient(37))
                sql, parameters = self.cursor.execute.call_args.args
                self.assertNotIn(expected, sql)
                self.assertEqual(parameters[-1], expected)

    def test_rejects_ambiguous_or_malformed_results_after_draining(self):
        empty_matches = (MATCH_COLUMNS, [])
        matches = (MATCH_COLUMNS, [MATCH])
        new_id = (OUTPUT_COLUMNS, [(37,)])
        no_id = (OUTPUT_COLUMNS, [(None,)])
        for sets in (
            (empty_matches, no_id),
            (matches, new_id),
            (new_id, matches),
            (new_id,),
            (matches, (OUTPUT_COLUMNS, [])),
            (empty_matches, (OUTPUT_COLUMNS, [(37,), (38,)])),
            (empty_matches, (OUTPUT_COLUMNS, [(0,)])),
            (empty_matches, (OUTPUT_COLUMNS, [(True,)])),
            (empty_matches, new_id, (("Other",), [(1,)])),
            ((MATCH_COLUMNS, [(19,)]), no_id),
        ):
            with self.subTest(columns=[columns for columns, _ in sets]):
                self.set_results(*sets)
                self.cursor.nextset.reset_mock()
                with self.assertRaises(PatientRegistrationUnavailable):
                    register_patient(self.actor, **DETAILS)
                self.assertEqual(self.cursor.nextset.call_count, len(sets))

    def test_refuses_each_non_front_desk_staff_role_before_registration(self):
        for role in set(Role) - {Role.FRONT_DESK}:
            with self.subTest(role=role):
                self.actor.role_code = role
                with self.assertRaises(PatientRegistrationRoleDenied):
                    register_patient(self.actor, **DETAILS)
        self.connections.__getitem__.assert_not_called()

    def test_refuses_anonymous_disabled_and_unsaved_actors(self):
        for actor in (
            AnonymousUser(),
            StaffUser(role_code=Role.FRONT_DESK),
            StaffUser(pk=7, role_code=Role.FRONT_DESK, is_active=False),
        ):
            with self.subTest(actor=type(actor).__name__):
                with self.assertRaises(PatientRegistrationDenied) as denied:
                    register_patient(actor, **DETAILS)
                self.assertIs(type(denied.exception), PatientRegistrationDenied)
                with self.assertRaises(PatientRegistrationDenied):
                    audit_registration_role_denial(actor)
        self.connections.__getitem__.assert_not_called()

    def test_audits_local_role_refusal_without_registration_inputs(self):
        self.actor.role_code = Role.BILLING
        self.set_results(((), []))
        with self.assertRaises(PatientRegistrationRoleDenied):
            register_patient(self.actor, **DETAILS)
        audit_registration_role_denial(self.actor)

        self.connections.__getitem__.assert_called_once_with("default")
        sql, parameters = self.cursor.execute.call_args.args
        self.assertIn("EXEC audit.usp_LogSecurityEvent", sql)
        self.assertEqual(parameters, ("AccessDenied", "Denied", 7, "Patient_Register"))

    def test_does_not_audit_a_local_role_refusal_for_front_desk(self):
        with self.assertRaises(PatientRegistrationDenied):
            audit_registration_role_denial(self.actor)
        self.connections.__getitem__.assert_not_called()

    def test_audit_failure_is_generic_and_drops_the_driver_error(self):
        self.actor.role_code = Role.BILLING
        self.cursor.execute.side_effect = pyodbc.OperationalError("private diagnostic")
        with self.assertRaises(PatientRegistrationUnavailable) as raised:
            audit_registration_role_denial(self.actor)
        self.assertNotIn("private diagnostic", str(raised.exception))
        self.assertIsNone(raised.exception.__context__)

    def test_registration_and_audit_require_autocommit(self):
        for in_atomic_block, autocommit in ((True, True), (False, False)):
            with self.subTest(in_atomic_block=in_atomic_block, autocommit=autocommit):
                self.connection.in_atomic_block = in_atomic_block
                self.connection.get_autocommit.return_value = autocommit
                self.actor.role_code = Role.FRONT_DESK
                with self.assertRaises(PatientRegistrationUnavailable):
                    register_patient(self.actor, **DETAILS)
                self.actor.role_code = Role.BILLING
                with self.assertRaises(PatientRegistrationUnavailable):
                    audit_registration_role_denial(self.actor)
        self.connection.cursor.assert_not_called()
        self.connection.set_autocommit.assert_not_called()
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_not_called()

    def test_validates_all_input_widths_and_formats_before_contacting_sql(self):
        for field, invalid in (
            ("first_name", "S" * 51),
            ("first_name", "\ud800"),
            ("first_name", "  "),
            ("last_name", "𐐀" * 31),
            ("middle_name", "𐐀" * 26),
            ("date_of_birth", date(1899, 12, 31)),
            ("date_of_birth", date.max),
            ("date_of_birth", "1980-02-12"),
            ("date_of_birth", datetime(1980, 2, 12)),
            ("sex_at_birth", "Unknown"),
            ("address_line1", "A" * 101),
            ("address_line1", "Example\0Way"),
            ("address_line2", "𐐀" * 51),
            ("city", "S" * 61),
            ("city", None),
            ("state_code", "zz"),
            ("state_code", "ZZZ"),
            ("postal_code", "000001234"),
            ("postal_code", "０００００"),
            ("phone", "20255501011"),
            ("phone", "202-555-0101"),
        ):
            with self.subTest(field=field):
                with self.assertRaises(PatientRegistrationInvalid):
                    register_patient(self.actor, **(DETAILS | {field: invalid}))
        self.connections.__getitem__.assert_not_called()

    def test_maps_sql_diagnostics_without_exposing_raw_errors(self):
        for number, expected in (
            (229, PatientRegistrationDenied),
            (50001, PatientRegistrationDenied),
            (50002, PatientRegistrationUnavailable),
            (50005, PatientRegistrationUnavailable),
            (50006, PatientRegistrationInvalid),
        ):
            with self.subTest(number=number):
                self.cursor.execute.side_effect = pyodbc.ProgrammingError(
                    "42000", f"[42000] [SQL Server] private diagnostic ({number}) (SQLExecDirectW)"
                )
                with self.assertRaises(expected) as raised:
                    register_patient(self.actor, **DETAILS)
                self.assertIs(type(raised.exception), expected)
                self.assertNotIn("private diagnostic", str(raised.exception))
                self.assertIsNone(raised.exception.__context__)

    def test_rejects_a_late_error_even_after_receiving_an_output_id(self):
        self.connection.Database = mssql_python
        self.set_results(
            (MATCH_COLUMNS, []),
            (OUTPUT_COLUMNS, [(37,)]),
            mssql_python.ProgrammingError(
                "private diagnostic", "", sqlstate="42000", native_error=50001
            ),
        )
        with self.assertRaises(PatientRegistrationDenied) as raised:
            register_patient(self.actor, **DETAILS)
        self.assertIs(type(raised.exception), PatientRegistrationDenied)
        self.assertIsNone(raised.exception.__context__)
        self.assertEqual(self.cursor.fetchall.call_count, 2)
        self.cursor.close.assert_called_once_with()

    def test_missing_database_alias_is_generic(self):
        self.connections.__getitem__.side_effect = ConnectionDoesNotExist("private diagnostic")
        with self.assertRaises(PatientRegistrationUnavailable) as raised:
            register_patient(self.actor, **DETAILS)
        self.assertNotIn("private diagnostic", str(raised.exception))
        self.assertIsNone(raised.exception.__context__)


class RegistrationOverrideFormTests(SimpleTestCase):
    def test_codes_become_approved_ledger_reasons(self):
        for reason in RegistrationOverrideReason:
            with self.subTest(reason=reason):
                form = RegistrationOverrideForm({"reason": reason.name})
                self.assertTrue(form.is_valid())
                self.assertIs(form.cleaned_data["reason"], reason)

    def test_rejects_free_text_without_echoing_it(self):
        submitted_text = "Example patient identifier"
        form = RegistrationOverrideForm({"reason": submitted_text})
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["reason"], ["Choose an approved override reason."])


    def test_requires_an_explicit_selection(self):
        form = RegistrationOverrideForm({"reason": ""})
        self.assertEqual(form.fields["reason"].choices[0][0], "")
        self.assertFalse(form.is_valid())
