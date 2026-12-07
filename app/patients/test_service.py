from datetime import date
from unittest.mock import Mock, patch

import mssql_python
import pyodbc
from django.contrib.auth.models import AnonymousUser
from django.db.backends.utils import CursorWrapper
from django.db.utils import DatabaseErrorWrapper
from django.test import SimpleTestCase
from django.utils.functional import SimpleLazyObject

from accounts.models import Role, StaffUser
from patients.service import (
    PatientSearchDenied,
    PatientSearchInvalid,
    PatientSearchRoleDenied,
    PatientSearchUnavailable,
    search_patients,
)

_COLUMNS = ("PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth", "Phone")
_BIRTH_DATE = date(1980, 2, 12)
_PATIENT = (19, "Example", None, "Sample", _BIRTH_DATE, "2025550101")


class PatientSearchTests(SimpleTestCase):
    def setUp(self):
        self.actor = StaffUser(pk=7, role_code=Role.FRONT_DESK)
        self.cursor = Mock()
        self.connection = Mock(in_atomic_block=False, execute_wrappers=[], Database=pyodbc)
        self.connection.get_autocommit.return_value = True
        self.connection.wrap_database_errors = DatabaseErrorWrapper(self.connection)
        self.connection.cursor.return_value = CursorWrapper(self.cursor, self.connection)
        self.connections = self.enterContext(patch("patients.service.connections"))
        self.connections.__getitem__.return_value = self.connection

    def set_results(self, *sets):
        pending = iter(sets)

        def nextset():
            result = next(pending, None)
            if result is None:
                return None
            columns, rows = result
            self.cursor.description = [(column,) for column in columns]
            self.cursor.fetchall.return_value = rows
            return True

        nextset()
        self.cursor.nextset.side_effect = nextset

    def test_binds_parameters_routes_lazy_staff_user_and_drains_results(self):
        self.set_results(((), []), (_COLUMNS, [_PATIENT]), ((), []))
        actor = SimpleLazyObject(lambda: self.actor)
        results = search_patients(
            actor, last_name_prefix="Sa%_", date_of_birth=_BIRTH_DATE, phone="2025550101"
        )

        self.connections.__getitem__.assert_called_once_with("rt_frontdesk")
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("EXEC api.usp_Patient_Search", sql)
        self.assertEqual(sql.count("%s"), 4)
        self.assertNotIn("Sa%_", sql)
        self.assertEqual(params, (7, "Sa%_", _BIRTH_DATE, "2025550101"))
        self.assertEqual(results, [dict(zip(_COLUMNS, _PATIENT))])
        self.assertEqual(self.cursor.nextset.call_count, 3)
        self.cursor.close.assert_called_once_with()

    def test_uses_only_the_search_role_aliases_and_returns_empty_results(self):
        for role, alias in (
            (Role.PROVIDER, "rt_provider"),
            (Role.NURSE, "rt_nurse"),
            (Role.MEDICAL_ASSISTANT, "rt_ma"),
            (Role.FRONT_DESK, "rt_frontdesk"),
            (Role.BILLING, "rt_billing"),
        ):
            with self.subTest(role=role):
                self.actor.role_code = role.value
                self.set_results((_COLUMNS, []))
                self.assertEqual(search_patients(self.actor, phone="2025550101"), [])
                self.connections.__getitem__.assert_called_with(alias)
                self.assertEqual(self.cursor.execute.call_args.args[1], (7, None, None, "2025550101"))

    def test_denies_ineligible_actors_before_database_access(self):
        for actor, expected in (
            (AnonymousUser(), PatientSearchDenied),
            (StaffUser(role_code=Role.PROVIDER), PatientSearchDenied),
            (StaffUser(pk=7, role_code=Role.PROVIDER, is_active=False), PatientSearchDenied),
            (StaffUser(pk=7, role_code=Role.PRACTICE_MANAGER), PatientSearchRoleDenied),
            (StaffUser(pk=7, role_code=Role.SYSTEM_ADMIN), PatientSearchRoleDenied),
        ):
            with self.subTest(actor=type(actor).__name__, role=getattr(actor, "role_code", None)):
                with self.assertRaises(expected) as raised:
                    search_patients(actor, last_name_prefix="Sa")
                self.assertIs(type(raised.exception), expected)
        self.connections.__getitem__.assert_not_called()

    def test_refuses_transactions_without_altering_them(self):
        for in_atomic_block, autocommit in ((True, True), (False, False)):
            with self.subTest(in_atomic_block=in_atomic_block, autocommit=autocommit):
                self.connection.in_atomic_block = in_atomic_block
                self.connection.get_autocommit.return_value = autocommit
                with self.assertRaises(PatientSearchUnavailable):
                    search_patients(self.actor, last_name_prefix="Sa")
        self.connection.cursor.assert_not_called()
        self.connection.set_autocommit.assert_not_called()
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_not_called()

    def test_rejects_criteria_that_could_be_truncated_or_converted(self):
        for criteria in (
            {"last_name_prefix": "S" * 61},
            {"last_name_prefix": "𐐀" * 31},
            {"date_of_birth": "1980-02-12"},
            {"phone": "20255501011"},
        ):
            with self.subTest(field=next(iter(criteria))):
                with self.assertRaises(PatientSearchInvalid):
                    search_patients(self.actor, **criteria)
        self.connections.__getitem__.assert_not_called()

    def test_translates_native_odbc_error_numbers_with_safe_messages(self):
        for number, expected in (
            (229, PatientSearchDenied),
            (50001, PatientSearchDenied),
            (50002, PatientSearchUnavailable),
            (50006, PatientSearchInvalid),
        ):
            with self.subTest(number=number):
                self.cursor.execute.side_effect = pyodbc.ProgrammingError(
                    "42000", f"[42000] [SQL Server] private diagnostic ({number}) (SQLExecDirectW)"
                )
                with self.assertRaises(expected) as raised:
                    search_patients(self.actor, last_name_prefix="Sa")
                self.assertNotIn("private diagnostic", str(raised.exception))
                self.assertIsNone(raised.exception.__context__)

    def test_discards_rows_when_advancing_to_the_next_result_fails(self):
        self.connection.Database = mssql_python
        self.set_results((_COLUMNS, [_PATIENT]))
        self.cursor.nextset.side_effect = mssql_python.ProgrammingError(
            "private diagnostic", "", sqlstate="42000", native_error=50001
        )

        with self.assertRaises(PatientSearchDenied) as raised:
            search_patients(self.actor, last_name_prefix="Sa")
        self.assertNotIn("private diagnostic", str(raised.exception))
        self.assertIsNone(raised.exception.__context__)
        self.cursor.fetchall.assert_called_once_with()
        self.cursor.close.assert_called_once_with()

    def test_unexpected_result_sets_cannot_return_rows(self):
        self.set_results((("Unexpected",), [(1,)]), (_COLUMNS, [_PATIENT]))
        with self.assertRaises(PatientSearchUnavailable):
            search_patients(self.actor, last_name_prefix="Sa")
        self.assertEqual(self.cursor.fetchall.call_count, 2)
        self.assertEqual(self.cursor.nextset.call_count, 2)
