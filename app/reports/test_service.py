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
from reports import service
from reports.billing_csv import billing_csv_response, safe_cell

_BILLING = service.BILLING_ENCOUNTERS.result_sets[0]
_EVENTS = service.SECURITY_EVENTS.result_sets[0]
_AT = datetime(2026, 12, 5, 9, 30)


def billing_row(**overrides):
    values = dict(zip(_BILLING, (
        41, date(2026, 12, 5), 8, "Example", "Sample", date(1958, 11, 2),
        "Example Health", "SYN123", "GRP1", None, None, "Synthetic Provider", "E11.9, I10", True,
    )))
    values.update(overrides)
    return tuple(values[column] for column in _BILLING)


def event_row(**overrides):
    values = dict(zip(_EVENTS, (
        9, _AT, "SignInFailed", "Failure", "synthetic_user", "Nurse", "192.0.2.4", None, None, None, None, None,
    )))
    values.update(overrides)
    return tuple(values[column] for column in _EVENTS)


class ReportServiceTests(SimpleTestCase):
    def setUp(self):
        self.actor = StaffUser(pk=7, role_code=Role.BILLING)
        self.cursor = Mock(description=None)
        self.connection = Mock(in_atomic_block=False, execute_wrappers=[], Database=pyodbc)
        self.connection.get_autocommit.return_value = True
        self.connection.wrap_database_errors = DatabaseErrorWrapper(self.connection)
        self.connection.cursor.return_value = CursorWrapper(self.cursor, self.connection)
        self.connections = self.enterContext(patch("reports.service.connections"))
        self.connections.__getitem__.return_value = self.connection

    def set_results(self, *sets):
        pending = iter(sets)

        def nextset():
            result = next(pending, None)
            if result is None:
                return None
            columns, rows = result
            self.cursor.description = [(column,) for column in columns] if columns else None
            self.cursor.fetchall.return_value = rows
            return True

        nextset()
        self.cursor.nextset.side_effect = nextset

    def test_billing_binds_named_filters_on_the_billing_connection(self):
        self.set_results((_BILLING, [billing_row()]))
        rows = service.billing_encounters(
            SimpleLazyObject(lambda: self.actor), from_date=date(2026, 12, 1), to_date=date(2026, 12, 5),
            provider_id=3, client_ip="192.0.2.8",
        )
        self.connections.__getitem__.assert_called_once_with("rt_billing")
        sql, params = self.cursor.execute.call_args.args
        self.assertEqual(sql, (
            "EXEC rpt.usp_BillingEncounters @ActingUserId = %s, @FromDate = %s, @ToDate = %s, "
            "@ProviderStaffUserId = %s, @ForExport = %s, @ClientIp = %s;"
        ))
        self.assertEqual(params, (7, date(2026, 12, 1), date(2026, 12, 5), 3, False, "192.0.2.8"))
        self.assertEqual(rows, [dict(zip(_BILLING, billing_row()))])
        self.cursor.close.assert_called_once_with()

    def test_blank_filters_are_sql_nulls_so_the_procedure_defaults_apply(self):
        self.set_results((_BILLING, []))
        self.assertEqual(service.billing_encounters(self.actor), [])
        self.assertEqual(self.cursor.execute.call_args.args[1], (7, None, None, None, False, None))

    def test_csv_export_asks_sql_to_audit_an_export(self):
        self.set_results((_BILLING, [billing_row()]))
        service.billing_encounters(self.actor, for_export=True)
        self.assertEqual(self.cursor.execute.call_args.args[1], (7, None, None, None, True, None))
        with self.assertRaises(service.ReportInvalid):
            service.billing_encounters(self.actor, for_export=1)

    def test_security_events_uses_each_permitted_role_connection(self):
        for role, alias in ((Role.PRACTICE_MANAGER, "rt_manager"), (Role.SYSTEM_ADMIN, "rt_sysadmin")):
            with self.subTest(role=role):
                self.actor.role_code = role
                self.set_results((_EVENTS, [event_row()]))
                rows = service.security_events(self.actor, event_type="SignInFailed")
                self.connections.__getitem__.assert_called_with(alias)
                self.assertEqual(rows[0]["Username"], "synthetic_user")
                self.assertEqual(self.cursor.execute.call_args.args[1], (7, None, None, "SignInFailed", None))

    def test_system_admin_never_receives_patient_details(self):
        self.actor.role_code = Role.SYSTEM_ADMIN
        self.set_results((_EVENTS, [event_row(EventType="BreakGlass", PatientName="Hidden Name")]))
        with self.assertRaises(service.ReportUnavailable):
            service.security_events(self.actor)
        self.actor.role_code = Role.PRACTICE_MANAGER
        self.set_results((_EVENTS, [event_row(EventType="BreakGlass", PatientId=8, PatientName="Example Sample")]))
        self.assertEqual(service.security_events(self.actor)[0]["PatientName"], "Example Sample")

    def test_refuses_actors_roles_and_filters_before_connecting(self):
        for actor in (AnonymousUser(), StaffUser(role_code=Role.BILLING),
                      StaffUser(pk=7, role_code=Role.BILLING, is_active=False)):
            with self.subTest(actor=actor), self.assertRaises(service.ReportDenied):
                service.billing_encounters(actor)
        for role in (Role.NURSE, Role.FRONT_DESK, Role.SYSTEM_ADMIN):
            with self.subTest(role=role), self.assertRaises(service.ReportRoleDenied):
                service.billing_encounters(StaffUser(pk=7, role_code=role))
        with self.assertRaises(service.ReportRoleDenied):
            service.security_events(self.actor)
        for filters in (
            {"from_date": date(2026, 12, 5), "to_date": date(2026, 12, 4)},
            {"from_date": date(2026, 9, 1), "to_date": date(2026, 12, 5)},
            {"from_date": "2026-12-01"},
            {"provider_id": 0},
            {"provider_id": "3"},
            {"to_date": date(9999, 12, 31)},
            {"from_date": date(1999, 12, 31)},
        ):
            with self.subTest(filters=filters), self.assertRaises(service.ReportInvalid):
                service.billing_encounters(self.actor, **filters)
        self.actor.role_code = Role.PRACTICE_MANAGER
        with self.assertRaises(service.ReportInvalid):
            service.security_events(self.actor, event_type="SignIn")
        self.connections.__getitem__.assert_not_called()

    def test_refuses_a_caller_transaction(self):
        self.connection.in_atomic_block = True
        with self.assertRaises(service.ReportUnavailable):
            service.billing_encounters(self.actor)
        self.cursor.execute.assert_not_called()

    def test_maps_driver_errors_without_chaining_diagnostics(self):
        for number, expected in ((229, service.ReportDenied), (50001, service.ReportDenied),
                                 (50006, service.ReportInvalid), (50003, service.ReportNotFound),
                                 (50002, service.ReportUnavailable), (1205, service.ReportUnavailable)):
            with self.subTest(number=number):
                self.cursor.execute.side_effect = pyodbc.Error(
                    "42000", f"[42000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Hidden ({number}) (SQLExecDirectW)"
                )
                with self.assertRaises(expected) as raised:
                    service.billing_encounters(self.actor)
                self.assertIsNone(raised.exception.__cause__)
                self.assertIsNone(raised.exception.__context__)
                self.assertNotIn("Hidden", str(raised.exception))

    def test_late_driver_failure_after_rows_prevents_success(self):
        self.connection.Database = mssql_python
        self.set_results((_BILLING, [billing_row()]))
        self.cursor.nextset.side_effect = mssql_python.ProgrammingError(
            "synthetic private diagnostic", "", sqlstate="42000", native_error=50001
        )
        with self.assertRaises(service.ReportDenied) as raised:
            service.billing_encounters(self.actor)
        self.cursor.fetchall.assert_called_once_with()
        self.assertIsNone(raised.exception.__context__)

    def test_rejects_a_changed_result_contract(self):
        for sets in (
            ((_BILLING[:-1], [billing_row()[:-1]]),),
            ((_BILLING, [billing_row()]), (_BILLING, [])),
            (((), []),),
            ((_BILLING, [billing_row()[:-1]]),),
        ):
            with self.subTest(sets=len(sets)):
                self.set_results(*sets)
                with self.assertRaises(service.ReportUnavailable):
                    service.billing_encounters(self.actor)

    def test_missing_connection_is_unavailable(self):
        self.connections.__getitem__.side_effect = ConnectionDoesNotExist("rt_billing")
        with self.assertRaises(service.ReportUnavailable):
            service.billing_encounters(self.actor)

    def test_denial_audit_names_only_the_report(self):
        service.audit_report_denial(self.actor, "RPT-8", "192.0.2.9")
        self.connections.__getitem__.assert_called_once_with("default")
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("EXEC audit.usp_LogSecurityEvent", sql)
        self.assertEqual(params, ("AccessDenied", "Denied", 7, "RPT-8", "192.0.2.9"))
        self.cursor.execute.side_effect = pyodbc.Error("08S01", "Hidden link failure")
        with self.assertRaises(service.ReportUnavailable):
            service.audit_report_denial(self.actor, "RPT-8")

    def test_reports_for_matches_the_grant_matrix(self):
        expected = {
            Role.PROVIDER: ["RPT-1", "RPT-2", "RPT-4", "RPT-9"],
            Role.NURSE: ["RPT-1", "RPT-2"],
            Role.BILLING: ["RPT-3", "RPT-4"],
            Role.PRACTICE_MANAGER: ["RPT-5", "RPT-6", "RPT-7", "RPT-8", "RPT-9"],
            Role.SYSTEM_ADMIN: ["RPT-8"],
            Role.MEDICAL_ASSISTANT: [],
            Role.FRONT_DESK: [],
        }
        for role, codes in expected.items():
            with self.subTest(role=role):
                self.assertEqual([report.code for report in service.reports_for(StaffUser(role_code=role))], codes)
        self.assertEqual(service.reports_for(AnonymousUser()), [])

    def test_each_report_binds_its_named_parameters_on_the_role_connection(self):
        cases = (
            (Role.NURSE, "rt_nurse", service.follow_up_due, {"months": 6, "diagnosis_code": "I10", "provider_id": 3},
             "EXEC rpt.usp_FollowUpDue @ActingUserId = %s, @Months = %s, @DiagnosisCode = %s, "
             "@ProviderStaffUserId = %s, @ClientIp = %s;", (7, 6, "I10", 3, None)),
            (Role.PROVIDER, "rt_provider", service.blood_pressure_above_goal,
             {"goal_systolic": 140, "goal_diastolic": 90},
             "EXEC rpt.usp_BloodPressureAboveGoal @ActingUserId = %s, @GoalSystolic = %s, @GoalDiastolic = %s, "
             "@ProviderStaffUserId = %s, @ClientIp = %s;", (7, 140, 90, None, None)),
            (Role.BILLING, "rt_billing", service.missing_codes, {"from_date": date(2026, 1, 1)},
             "EXEC rpt.usp_EncountersMissingCodes @ActingUserId = %s, @FromDate = %s, @ToDate = %s, "
             "@ProviderStaffUserId = %s, @ClientIp = %s;", (7, date(2026, 1, 1), None, None, None)),
            (Role.PRACTICE_MANAGER, "rt_manager", service.visit_volume,
             {"from_month": date(2026, 1, 15), "to_month": date(2026, 12, 31)},
             "EXEC rpt.usp_VisitVolume @ActingUserId = %s, @FromMonth = %s, @ToMonth = %s, "
             "@ProviderStaffUserId = %s, @ClientIp = %s;", (7, date(2026, 1, 1), date(2026, 12, 1), None, None)),
            (Role.PRACTICE_MANAGER, "rt_manager", service.access_by_patient, {"patient_id": 8},
             "EXEC rpt.usp_AccessByPatient @ActingUserId = %s, @PatientId = %s, @FromDate = %s, @ToDate = %s, "
             "@ClientIp = %s;", (7, 8, None, None, None)),
        )
        for role, alias, run, filters, sql, params in cases:
            report = next(report for report in service.REPORTS if report.procedure in sql)
            with self.subTest(report=report.code):
                self.actor.role_code = role
                self.set_results((report.result_sets[0], []))
                self.assertEqual(run(self.actor, **filters), [])
                self.connections.__getitem__.assert_called_with(alias)
                self.assertEqual(self.cursor.execute.call_args.args, (sql, params))

    def test_new_report_filters_are_checked_before_sql(self):
        for role, run, filters in (
            (Role.NURSE, service.follow_up_due, {"months": 61}),
            (Role.NURSE, service.follow_up_due, {"diagnosis_code": "I10'--"}),
            (Role.PROVIDER, service.blood_pressure_above_goal, {"goal_systolic": 89}),
            (Role.PROVIDER, service.blood_pressure_above_goal, {"goal_diastolic": "90"}),
            (Role.PROVIDER, service.missing_codes, {"from_date": date(2020, 1, 1), "to_date": date(2026, 1, 1)}),
            (Role.PRACTICE_MANAGER, service.visit_volume, {"from_month": date(2023, 1, 1), "to_month": date(2026, 1, 1)}),
            (Role.PRACTICE_MANAGER, service.visit_volume, {"to_month": date(9999, 12, 1)}),
            (Role.PRACTICE_MANAGER, service.access_by_patient, {"patient_id": "8"}),
            (Role.PRACTICE_MANAGER, service.access_by_user, {"staff_user_id": 0}),
            (Role.PRACTICE_MANAGER, service.patient_export, {"patient_id": None}),
        ):
            with self.subTest(run=run.__name__, filters=filters), self.assertRaises(service.ReportInvalid):
                self.actor.role_code = role
                run(self.actor, **filters)
        self.actor.role_code = Role.NURSE
        for run, filters in ((service.missing_codes, {}), (service.patient_export, {"patient_id": 8}),
                             (service.visit_volume, {})):
            with self.subTest(run=run.__name__), self.assertRaises(service.ReportRoleDenied):
                run(self.actor, **filters)
        self.connections.__getitem__.assert_not_called()

    def test_access_by_user_returns_both_result_sets(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        patients_columns, totals_columns = service.ACCESS_BY_USER.result_sets
        patient = (8, "Example", "Sample", date(1958, 11, 2), 3, 2, 1, 0, 1, 1, _AT, _AT)
        self.set_results((patients_columns, [patient]), (totals_columns, [("View", "Success", 2, 1)]))
        patients, totals = service.access_by_user(self.actor, staff_user_id=12)
        self.assertEqual(patients[0]["BreakGlassUses"], 1)
        self.assertEqual(totals, [{"EventType": "View", "Outcome": "Success", "Actions": 2, "AfterHoursActions": 1}])
        self.assertEqual(self.cursor.execute.call_args.args[1], (7, 12, None, None, None))
        self.set_results((patients_columns, [patient]))
        with self.assertRaises(service.ReportUnavailable):
            service.access_by_user(self.actor, staff_user_id=12)

    def test_patient_export_checks_all_ten_sections_and_the_patient(self):
        self.actor.role_code = Role.PROVIDER
        columns = service.PATIENT_EXPORT.result_sets
        patient = (8, "SYN8", "Example", None, "Sample", date(1958, 11, 2), "U", "1 Example Road", None,
                   "Testville", "NY", "00000", None, True, None)
        self.set_results((columns[0], [patient]), *((cols, []) for cols in columns[1:]))
        record = service.patient_export(self.actor, patient_id=8)
        self.assertEqual(tuple(record), service.EXPORT_SECTIONS)
        self.assertEqual(record["patient"][0]["MRN"], "SYN8")
        self.connections.__getitem__.assert_called_with("rt_provider")
        self.set_results((columns[0], [patient]), *((cols, []) for cols in columns[1:]))
        with self.assertRaises(service.ReportUnavailable):
            service.patient_export(self.actor, patient_id=9)
        self.set_results((columns[0], [patient]), *((cols, []) for cols in columns[1:-1]))
        with self.assertRaises(service.ReportUnavailable):
            service.patient_export(self.actor, patient_id=8)

    def test_manager_lookup_uses_the_name_and_birth_date_procedure(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        columns = ("PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth")
        self.set_results((columns, [(8, "Example", None, "Sample", date(1958, 11, 2))]))
        rows = service.find_patients(self.actor, last_name_prefix="Sa", date_of_birth=date(1958, 11, 2),
                                     client_ip="192.0.2.1")
        self.assertEqual(rows[0]["PatientId"], 8)
        self.connections.__getitem__.assert_called_once_with("rt_manager")
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("EXEC api.usp_Patient_Lookup", sql)
        self.assertEqual(params, (7, "Sa", date(1958, 11, 2), "192.0.2.1"))

    def test_provider_lookup_reuses_the_audited_patient_search(self):
        self.actor.role_code = Role.PROVIDER
        found = [{"PatientId": 8, "FirstName": "Example", "MiddleName": None, "LastName": "Sample",
                  "DateOfBirth": date(1958, 11, 2), "Phone": "0000000000"}]
        with patch("reports.service.patient_search.search_patients", return_value=found) as search:
            rows = service.find_patients(self.actor, last_name_prefix="Sa", date_of_birth=date(1958, 11, 2))
        search.assert_called_once_with(self.actor, last_name_prefix="Sa", date_of_birth=date(1958, 11, 2))
        self.assertNotIn("Phone", rows[0])
        with patch("reports.service.patient_search.search_patients",
                   side_effect=service.patient_search.PatientSearchUnavailable("Hidden")):
            with self.assertRaises(service.ReportUnavailable) as raised:
                service.find_patients(self.actor, last_name_prefix="Sa", date_of_birth=date(1958, 11, 2))
        self.assertIsNone(raised.exception.__context__)

    def test_lookup_requires_a_name_and_birth_date_and_an_allowed_role(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        for filters in ({"last_name_prefix": "S", "date_of_birth": date(1958, 11, 2)},
                        {"last_name_prefix": "Sa", "date_of_birth": None},
                        {"last_name_prefix": "x" * 61, "date_of_birth": date(1958, 11, 2)}):
            with self.subTest(filters=filters), self.assertRaises(service.ReportInvalid):
                service.find_patients(self.actor, **filters)
        for role in (Role.NURSE, Role.BILLING, Role.SYSTEM_ADMIN):
            with self.subTest(role=role), self.assertRaises(service.ReportRoleDenied):
                self.actor.role_code = role
                service.find_patients(self.actor, last_name_prefix="Sa", date_of_birth=date(1958, 11, 2))
        self.connections.__getitem__.assert_not_called()


class BillingCsvTests(SimpleTestCase):
    def test_neutralizes_spreadsheet_formulas(self):
        for value in ("=HYPERLINK(1)", "+1", "-1", "@SUM(A1)", "\tX", "\rX",
                      " =1+1", "   @SUM(A1)", "\u00a0-2", "\n+cmd", "\r\n=1", " \t=1", "\u3000=1", "\t", " \r"):
            with self.subTest(value=value):
                self.assertEqual(safe_cell(value), "'" + value)
        for value in ("Sample-Example", "a=b", "O'Brien", " Smith", "E11.9, I10", ""):
            with self.subTest(value=value):
                self.assertEqual(safe_cell(value), value)
        self.assertEqual(safe_cell(None), "")
        self.assertEqual(safe_cell(True), "Yes")
        self.assertEqual(safe_cell(date(2026, 12, 5)), "2026-12-05")
        self.assertEqual(safe_cell(41), "41")

    def test_attachment_is_private_and_uses_the_given_rows(self):
        row = dict(zip(_BILLING, billing_row(LastName="=cmd|' /C calc'!A0", PrimaryMemberId="+SYN",
                                             PrimaryGroup=" @GRP", IsSigned=False)))
        response = billing_csv_response([row], from_date=date(2026, 12, 1), to_date=date(2026, 12, 5))
        body = response.content.decode()
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertEqual(
            response["Content-Disposition"], 'attachment; filename="billing-encounters-2026-12-01-to-2026-12-05.csv"',
        )
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(body.startswith("Visit date,Encounter,Last name,First name,Date of birth,"))
        self.assertIn("2026-12-05,41,'=cmd|' /C calc'!A0,Example,1958-11-02,Example Health,'+SYN,' @GRP,,,", body)
        self.assertTrue(body.endswith(",No\r\n"))
        self.assertEqual(
            billing_csv_response([], from_date=None, to_date=None)["Content-Disposition"],
            'attachment; filename="billing-encounters.csv"',
        )
