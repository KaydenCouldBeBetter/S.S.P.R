from datetime import datetime
from decimal import Decimal
from unittest.mock import Mock, call, patch

import mssql_python
import pyodbc
from django.contrib.auth.models import AnonymousUser
from django.db.backends.utils import CursorWrapper
from django.db.utils import DatabaseErrorWrapper
from django.test import SimpleTestCase
from django.utils.functional import SimpleLazyObject
from django.views.debug import ExceptionReporter

from accounts.models import Role, StaffUser
from clinical import vitals
from clinical.vitals import (
    VitalsConflict,
    VitalsDenied,
    VitalsInvalid,
    VitalsNotFound,
    VitalsRoleDenied,
    VitalsUnavailable,
    list_vitals,
    mark_vitals_error,
    save_vitals,
)

_COLUMNS = (
    "VitalsId", "EncounterId", "TakenAt", "SystolicMmHg", "DiastolicMmHg", "PulseBpm",
    "TempF", "WeightLb", "HeightIn", "SpO2Pct", "RespRatePerMin", "PainScore", "Position", "VitalsNote",
    "Status", "ChangeReason", "LastChangedBy", "LastChangedAtUtc",
)
_ID_COLUMNS = ("SavedVitalsId",)


class VitalsTests(SimpleTestCase):
    def setUp(self):
        self.actor = StaffUser(pk=7, role_code=Role.MEDICAL_ASSISTANT)
        self.cursor = Mock()
        self.connection = Mock(in_atomic_block=False, execute_wrappers=[], Database=pyodbc)
        self.connection.get_autocommit.return_value = True
        self.connection.wrap_database_errors = DatabaseErrorWrapper(self.connection)
        self.connection.cursor.return_value = CursorWrapper(self.cursor, self.connection)
        self.connections = self.enterContext(patch("clinical.vitals.connections"))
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

    def test_save_binds_values_and_reads_output_after_draining(self):
        self.set_results(((), []), (_ID_COLUMNS, [(9,)]), ((), []))
        saved = save_vitals(
            SimpleLazyObject(lambda: self.actor), encounter_id=5, systolic_mmhg=180,
            diastolic_mmhg=120, pulse_bpm=72, temp_f=Decimal("98.60"), weight_lb=1000,
            height_in=Decimal("61.7"), spo2_pct=100,
        )

        self.assertEqual(saved, 9)
        self.connections.__getitem__.assert_called_once_with("rt_ma")
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("DECLARE @saved_id int", sql)
        self.assertIn("EXEC api.usp_Vitals_Save", sql)
        self.assertIn("@SavedVitalsId = @saved_id OUTPUT", sql)
        self.assertIn("SELECT @saved_id AS SavedVitalsId", sql)
        self.assertEqual(sql.count("%s"), 15)
        self.assertEqual(
            params, (7, 5, None, 180, 120, 72, Decimal("98.6"), Decimal("1000.0"),
                     Decimal("61.7"), 100, None, None, None, None, None)
        )
        self.assertEqual(params[6].as_tuple().exponent, -1)
        self.assertEqual(self.cursor.nextset.call_count, 3)
        self.cursor.close.assert_called_once_with()

    def test_nurse_correction_binds_encounter_and_a_reason(self):
        self.actor.role_code = Role.NURSE
        self.set_results((_ID_COLUMNS, [(9,)]))
        reason = "Synthetic ' retake"

        self.assertEqual(
            save_vitals(self.actor, encounter_id=5, vitals_id=9, pulse_bpm=75, change_reason=reason),
            9,
        )
        self.connections.__getitem__.assert_called_once_with("rt_nurse")
        sql, params = self.cursor.execute.call_args.args
        self.assertNotIn(reason, sql)
        self.assertEqual(params, (7, 5, 9, None, None, 75, None, None, None, None, None, None, None, None, reason))

    def test_save_binds_respiratory_rate_pain_position_and_note(self):
        self.set_results((_ID_COLUMNS, [(9,)]))
        save_vitals(self.actor, encounter_id=5, resp_rate_per_min=16, pain_score=0,
                    position="Sitting", vitals_note=" Synthetic left arm ")
        _, params = self.cursor.execute.call_args.args
        self.assertEqual(params[10:14], (16, 0, "Sitting", "Synthetic left arm"))

    def test_new_vitals_fields_are_checked_before_sql(self):
        for values in ({"resp_rate_per_min": 3}, {"resp_rate_per_min": 61}, {"pain_score": 11},
                       {"pain_score": -1}, {"pulse_bpm": 72, "position": "Kneeling"},
                       {"pulse_bpm": 72, "vitals_note": "x" * 201}, {"position": "Sitting"}):
            with self.subTest(values=values), self.assertRaises(VitalsInvalid):
                save_vitals(self.actor, encounter_id=5, **values)
        self.cursor.execute.assert_not_called()

    def test_mark_error_derives_patient_and_verifies_encounter_before_writing(self):
        at = datetime(2026, 12, 6)
        encounter = (5, 8, at, "Signed", 2, "Synthetic Provider", at, "Synthetic Provider")
        reading = (
            9, 5, at, None, None, 72, None, None, None, None, None, None, None, None, "Active", None, "Synthetic Staff", at,
        )
        with patch.object(vitals, "_call", side_effect=[[encounter], [reading], None]) as execute:
            mark_vitals_error(self.actor, encounter_id=5, vitals_id=9, reason=" Retaken ")
        self.assertEqual(execute.call_args_list, [
            call("rt_ma", vitals._ENCOUNTER_SQL, (7, 5), expected_columns=vitals._ENCOUNTER_COLUMNS),
            call("rt_ma", vitals._LIST_SQL, (7, 8), expected_columns=_COLUMNS),
            call("rt_ma", vitals._MARK_ERROR_SQL, (7, 9, "Retaken")),
        ])

    def test_mark_error_refuses_a_reading_bound_to_another_encounter(self):
        at = datetime(2026, 12, 6)
        encounter = (5, 8, at, "CheckedIn", 2, "Synthetic Provider", None, None)
        reading = (
            9, 4, at, None, None, 72, None, None, None, None, None, None, None, None, "Active", None, "Synthetic Staff", at,
        )
        with patch.object(vitals, "_call", side_effect=[[encounter], [reading]]) as execute:
            with self.assertRaises(VitalsNotFound):
                mark_vitals_error(self.actor, encounter_id=5, vitals_id=9, reason="Synthetic retake")
        self.assertEqual(execute.call_count, 2)

    def test_list_returns_complete_rows_across_encounters_in_sql_order(self):
        at = datetime(2026, 12, 6, 12, 30)
        rows = [
            (9, 5, at, None, None, 72, None, None, None, None, None, None, None, None, "EnteredInError",
             "Synthetic retake", "Synthetic Staff", at),
            (6, 4, at, 120, 80, None, Decimal("98.6"), None, None, None, 16, 0, "Sitting", "Synthetic note",
             "Active", None, "Synthetic Staff", at),
        ]
        for role, alias in (
            (Role.PROVIDER, "rt_provider"), (Role.NURSE, "rt_nurse"),
            (Role.MEDICAL_ASSISTANT, "rt_ma"),
        ):
            with self.subTest(role=role):
                self.actor.role_code = role
                self.set_results((_COLUMNS, rows))
                self.assertEqual(list_vitals(self.actor, patient_id=8), [dict(zip(_COLUMNS, r)) for r in rows])
                self.connections.__getitem__.assert_called_with(alias)
                sql, params = self.cursor.execute.call_args.args
                self.assertIn("EXEC api.usp_Vitals_List", sql)
                self.assertEqual(params, (7, 8))

        self.set_results((_COLUMNS, []))
        self.assertEqual(list_vitals(self.actor, patient_id=8), [])

    def test_rejects_actors_and_roles_before_connecting(self):
        for actor in (AnonymousUser(), StaffUser(role_code=Role.NURSE),
                      StaffUser(pk=7, role_code=Role.NURSE, is_active=False)):
            with self.assertRaises(VitalsDenied):
                list_vitals(actor, patient_id=8)

        for role in (Role.PROVIDER, Role.FRONT_DESK, Role.BILLING, Role.PRACTICE_MANAGER, Role.SYSTEM_ADMIN):
            with self.subTest(role=role):
                self.actor.role_code = role
                with self.assertRaises(VitalsRoleDenied):
                    save_vitals(self.actor, encounter_id=5, pulse_bpm=72)
                with self.assertRaises(VitalsRoleDenied):
                    mark_vitals_error(self.actor, encounter_id=5, vitals_id=9, reason="Synthetic retake")
                if role != Role.PROVIDER:
                    with self.assertRaises(VitalsRoleDenied):
                        list_vitals(self.actor, patient_id=8)
        self.connections.__getitem__.assert_not_called()

    def test_rejects_bad_ids_missing_measurements_and_sql_range_violations(self):
        for values in (
            {}, {"systolic_mmhg": 120}, {"diastolic_mmhg": 80},
            {"systolic_mmhg": 90, "diastolic_mmhg": 90},
            {"systolic_mmhg": 301, "diastolic_mmhg": 20},
            {"systolic_mmhg": 49, "diastolic_mmhg": 20},
            {"systolic_mmhg": 120, "diastolic_mmhg": 19},
            {"systolic_mmhg": 250, "diastolic_mmhg": 201},
            {"pulse_bpm": 19}, {"pulse_bpm": 251}, {"pulse_bpm": True},
            {"temp_f": 89}, {"temp_f": 111}, {"temp_f": Decimal("98.61")},
            {"temp_f": Decimal("sNaN")}, {"weight_lb": Decimal("Infinity")},
            {"weight_lb": 0}, {"weight_lb": Decimal("1000.1")}, {"height_in": 9},
            {"height_in": Decimal("96.1")}, {"spo2_pct": 49}, {"spo2_pct": 101},
            {"encounter_id": 2**31, "pulse_bpm": 72}, {"vitals_id": False, "pulse_bpm": 72},
        ):
            with self.subTest(values=values), self.assertRaises(VitalsInvalid):
                save_vitals(self.actor, **({"encounter_id": 5} | values))
        with self.assertRaises(VitalsInvalid):
            list_vitals(self.actor, patient_id="8")
        with self.assertRaises(VitalsInvalid):
            mark_vitals_error(self.actor, encounter_id=5, vitals_id=0, reason="Synthetic retake")
        self.connections.__getitem__.assert_not_called()

    def test_reasons_required_and_fit_nvarchar_in_utf16(self):
        for reason in (None, "  ", "x" * 201, "𐐀" * 101, "\ud800"):
            with self.subTest(reason=repr(reason)):
                with self.assertRaises(VitalsInvalid) as raised:
                    save_vitals(self.actor, encounter_id=5, vitals_id=9, pulse_bpm=72, change_reason=reason)
                self.assertIsNone(raised.exception.__context__)
                with self.assertRaises(VitalsInvalid):
                    mark_vitals_error(self.actor, encounter_id=5, vitals_id=9, reason=reason)
        self.connections.__getitem__.assert_not_called()

        self.set_results((_ID_COLUMNS, [(9,)]))
        save_vitals(self.actor, encounter_id=5, vitals_id=9, pulse_bpm=72, change_reason="𐐀" * 100)
        self.assertEqual(self.cursor.execute.call_args.args[1][-1], "𐐀" * 100)

    def test_refuses_transaction_states_without_altering_them(self):
        for in_atomic_block, autocommit in ((True, True), (False, False)):
            with self.subTest(in_atomic_block=in_atomic_block):
                self.connection.in_atomic_block = in_atomic_block
                self.connection.get_autocommit.return_value = autocommit
                with self.assertRaises(VitalsUnavailable):
                    list_vitals(self.actor, patient_id=8)
        self.connection.cursor.assert_not_called()
        self.connection.set_autocommit.assert_not_called()
        self.connection.commit.assert_not_called()
        self.connection.rollback.assert_not_called()

    def test_maps_sql_errors_without_leaking_driver_diagnostics(self):
        for number, expected in (
            (229, VitalsDenied), (50001, VitalsDenied), (50002, VitalsUnavailable),
            (50003, VitalsNotFound), (50005, VitalsConflict), (50006, VitalsInvalid),
            (547, VitalsInvalid), (9002, VitalsUnavailable),
        ):
            with self.subTest(number=number):
                self.cursor.execute.side_effect = pyodbc.ProgrammingError(
                    "42000", f"[42000] [SQL Server] synthetic private diagnostic ({number}) (SQLExecDirectW)"
                )
                with self.assertRaises(expected) as raised:
                    mark_vitals_error(self.actor, encounter_id=5, vitals_id=9, reason="Synthetic retake")
                self.assertNotIn("private diagnostic", str(raised.exception))
                self.assertIsNone(raised.exception.__context__)
                self.assertIsNone(raised.exception.__cause__)

    def test_late_driver_failure_prevents_success_after_reading_output(self):
        self.connection.Database = mssql_python
        self.set_results((_ID_COLUMNS, [(9,)]))
        self.cursor.nextset.side_effect = mssql_python.ProgrammingError(
            "synthetic private diagnostic", "", sqlstate="42000", native_error=50005
        )
        with self.assertRaises(VitalsConflict) as raised:
            save_vitals(self.actor, encounter_id=5, pulse_bpm=72)
        self.cursor.fetchall.assert_called_once_with()
        self.cursor.close.assert_called_once_with()
        self.assertIsNone(raised.exception.__context__)

    def test_exception_report_redacts_invalid_measurement_and_correction_reason(self):
        measurement = "SyntheticPrivateMeasurement"
        reason = "SyntheticPrivateReason"
        try:
            save_vitals(self.actor, encounter_id=5, vitals_id=9, pulse_bpm=measurement, change_reason=reason)
        except VitalsInvalid as error:
            report = ExceptionReporter(None, type(error), error, error.__traceback__)
            service_frames = [frame for frame in report.get_traceback_frames()
                              if frame["filename"].endswith("clinical/vitals.py")]
            self.assertTrue(service_frames)
            for frame in service_frames:
                self.assertNotIn(measurement, repr(frame["vars"]))
                self.assertNotIn(reason, repr(frame["vars"]))
        else:
            self.fail("Invalid pulse was accepted")

    def test_rejects_missing_or_unexpected_result_sets_and_invalid_output(self):
        for sets in (
            (((), []),), ((_ID_COLUMNS, []),), ((_ID_COLUMNS, [(None,)]),),
            ((_ID_COLUMNS, [(9,), (10,)]),), ((_ID_COLUMNS, [(9,)]), (("Unexpected",), [(1,)])),
        ):
            with self.subTest(sets=sets):
                self.set_results(*sets)
                with self.assertRaises(VitalsUnavailable):
                    save_vitals(self.actor, encounter_id=5, pulse_bpm=72)
        self.set_results((("Unexpected",), []))
        with self.assertRaises(VitalsUnavailable):
            mark_vitals_error(self.actor, encounter_id=5, vitals_id=9, reason="Synthetic retake")
        self.set_results(((), []))
        with self.assertRaises(VitalsUnavailable):
            list_vitals(self.actor, patient_id=8)
