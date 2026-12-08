import re
from datetime import date, datetime
from unittest.mock import patch

from django.contrib.sessions.backends.signed_cookies import SessionStore
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from accounts.models import Role, StaffUser
from patients.test_search import without_database_mfa_gate
from reports import selection, service
from reports.charts import visit_volume_chart

_AT = datetime(2026, 12, 6, 19, 42)
_PATIENT = {"PatientId": 8, "FirstName": "Example", "MiddleName": None, "LastName": "Sample",
            "DateOfBirth": date(1958, 11, 2)}


def offer_of(response):
    return re.search(r'name="offer" value="([-\w]+)"', response.content.decode())[1]


def export_record(patient_id=8):
    return {
        "patient": [{"PatientId": patient_id, "MRN": "SYN8", "FirstName": "Example", "MiddleName": None,
                     "LastName": "Sample", "DateOfBirth": date(1958, 11, 2), "SexAtBirth": "U",
                     "AddressLine1": "1 Example Road", "AddressLine2": None, "City": "Testville",
                     "StateCode": "NY", "PostalCode": "00000", "Phone": None, "IsActive": True,
                     "InactiveReason": None}],
        "problems": [{"DiagnosisCode": "I10", "Description": "Essential hypertension", "Comment": None,
                      "OnsetDate": date(2019, 1, 1), "ResolvedDate": None, "Status": "EnteredInError",
                      "ChangeReason": "Synthetic wrong chart"}],
        "medications": [{"MedicationId": 3, "DrugName": "Synthetic drug", "DoseAmount": 5, "DoseUnit": "mg",
                         "Route": "oral", "Frequency": "daily", "StartDate": date(2026, 6, 2), "EndDate": None,
                         "Status": "Active", "OutsidePrescriber": None}],
        "medication_history": [{"MedicationId": 3, "DrugName": "Synthetic drug", "DoseAmount": 10, "DoseUnit": "mg",
                                "Frequency": "daily", "Status": "Active", "ChangeReason": "Synthetic dose change",
                                "ChangedBy": "Synthetic Provider", "ChangedAtUtc": _AT}],
        "allergies": [],
        "encounters": [{"EncounterId": 41, "CheckInAtUtc": _AT, "Status": "Signed", "ChiefComplaint": "Synthetic cough",
                        "IntakeNotes": None, "Provider": "Synthetic Provider", "SignedAtUtc": _AT,
                        "NoteText": "Synthetic note", "Assessment": "Synthetic assessment", "PlanText": "Synthetic plan"}],
        "addenda": [{"EncounterId": 41, "AddendumText": "Synthetic addendum", "CreatedAtUtc": _AT,
                     "CreatedBy": "Synthetic Provider"}],
        "diagnoses": [{"EncounterId": 41, "DiagnosisCode": "J20.9", "Description": "Acute bronchitis",
                       "Sequence": 1, "Status": "Active", "ChangeReason": None}],
        "vitals": [],
        "amendments": [{"EncounterId": None, "RequestedOn": date(2026, 12, 1), "RequestedBy": "Patient",
                        "TargetDescription": "Synthetic target", "AmendmentText": "Synthetic amendment",
                        "Decision": "Accepted", "DenialReason": None, "RecordedAtUtc": _AT}],
    }


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies",
                   SESSION_SERIALIZER="django.contrib.sessions.serializers.JSONSerializer")
@without_database_mfa_gate
class ReportPageTests(SimpleTestCase):
    def setUp(self):
        self.actor = StaffUser(id=7, username="synthetic_staff", role_code=Role.PROVIDER)
        self.enterContext(patch("django.contrib.auth.get_user", return_value=self.actor))
        self.enterContext(patch("reports.forms.provider_choices", return_value=[("", "All providers"), (7, "Me")]))
        self.enterContext(patch("reports.forms.staff_choices", return_value=[("", "Choose"), (12, "Lee, Jordan – Nurse")]))
        self.deny = self.enterContext(patch.object(service, "audit_report_denial"))
        self.client = Client()

    def patch_service(self, name, **kwargs):
        return self.enterContext(patch.object(service, name, **kwargs))

    def test_clinical_names_open_the_chart_and_billing_names_are_plain(self):
        rows = [{"EncounterId": 41, "VisitDate": date(2026, 12, 5), "PatientId": 8, "FirstName": "Example",
                 "LastName": "Sample", "Provider": "Synthetic Provider"}]
        run = self.patch_service("missing_codes", return_value=rows)
        url = reverse("reports:missing_codes")
        self.assertContains(self.client.get(url), '<option value="7" selected>Me</option>', html=True)
        response = self.client.post(url, {"provider_id": "7"})
        run.assert_called_once_with(self.actor, from_date=None, to_date=None, provider_id=7, client_ip="127.0.0.1")
        self.assertContains(response, reverse("patients:open_chart"))
        self.assertContains(response, 'name="patient_id" value="8"')
        self.assertContains(response, "1 signed visit has no diagnosis code")
        self.actor.role_code = Role.BILLING
        response = self.client.post(url, {})
        self.assertNotContains(response, reverse("patients:open_chart"))
        self.assertContains(response, "Sample, Example")

    def test_follow_up_and_blood_pressure_render_and_label_goals(self):
        self.actor.role_code = Role.NURSE
        self.patch_service("follow_up_due", return_value=[{
            "PatientId": 8, "FirstName": "Example", "LastName": "Sample", "DateOfBirth": date(1958, 11, 2),
            "DiagnosisCode": "I10", "Problem": "Essential hypertension", "LastVisitAtUtc": None, "LastProvider": None,
        }])
        response = self.client.post(reverse("reports:follow_up_due"), {"diagnosis_code": "i10", "months": "6"})
        service.follow_up_due.assert_called_once_with(
            self.actor, diagnosis_code="I10", months=6, provider_id=None, client_ip="127.0.0.1",
        )
        self.assertContains(response, "1 patient due for follow-up")
        self.assertContains(response, "No visit on record")
        self.assertContains(response, reverse("patients:open_chart"))
        self.patch_service("blood_pressure_above_goal", return_value=[{
            "PatientId": 8, "FirstName": "Example", "LastName": "Sample", "DateOfBirth": date(1958, 11, 2),
            "SystolicMmHg": 152, "DiastolicMmHg": 88, "TakenAtUtc": _AT, "Provider": "Synthetic Provider",
        }])
        response = self.client.post(reverse("reports:blood_pressure"), {"goal_systolic": "140", "goal_diastolic": "90"})
        self.assertContains(response, "1 patient above 140/90")
        self.assertContains(response, "152/88 · systolic above")
        self.assertEqual(self.client.post(reverse("reports:blood_pressure"), {"goal_systolic": "300"}).status_code, 400)

    def test_empty_results_explain_how_to_widen(self):
        self.actor.role_code = Role.NURSE
        self.patch_service("follow_up_due", return_value=[])
        response = self.client.post(reverse("reports:follow_up_due"), {"months": "6"})
        self.assertContains(response, "No patients are due for follow-up")
        self.assertContains(response, "6 months without a visit")

    def test_visit_volume_shows_a_chart_and_the_same_numbers_in_a_table(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        self.patch_service("visit_volume", return_value=[
            {"VisitMonth": date(2026, 10, 1), "ProviderStaffUserId": 3, "Provider": "Sam Diaz", "Visits": 82,
             "NewPatientVisits": 20, "EstablishedPatientVisits": 62},
            {"VisitMonth": date(2026, 10, 1), "ProviderStaffUserId": 4, "Provider": "Lee Park", "Visits": 66,
             "NewPatientVisits": 10, "EstablishedPatientVisits": 56},
            {"VisitMonth": date(2026, 11, 1), "ProviderStaffUserId": 3, "Provider": "Sam Diaz", "Visits": 79,
             "NewPatientVisits": 9, "EstablishedPatientVisits": 70},
        ])
        response = self.client.post(reverse("reports:visit_volume"), {"from_month": "2026-10", "to_month": "2026-11"})
        service.visit_volume.assert_called_once_with(
            self.actor, from_month=date(2026, 10, 1), to_month=date(2026, 11, 1), provider_id=None,
            client_ip="127.0.0.1",
        )
        self.assertContains(response, "227 visits, October 2026 to November 2026")
        self.assertContains(response, "Busiest month: October 2026 (148 visits). New patients were 17% of visits.")
        self.assertContains(response, '<svg viewBox="0 0 128 272"')
        self.assertContains(response, "<td class=\"number\">0</td>")
        self.assertNotContains(response, "open_chart")
        self.assertEqual(self.client.post(reverse("reports:visit_volume"),
                                          {"from_month": "2023-01", "to_month": "2026-01"}).status_code, 400)

    def test_chart_geometry_scales_to_the_busiest_month(self):
        chart = visit_volume_chart([
            {"month": date(2026, 1, 1), "total": 100, "new": 25, "established": 75},
            {"month": date(2026, 2, 1), "total": 50, "new": 0, "established": 50},
        ])
        first, second = chart["bars"]
        self.assertEqual((first["established_height"], first["new_height"]), (165.0, 55.0))
        self.assertEqual(first["new_y"], 24)
        self.assertEqual(second["established_height"], 110.0)
        self.assertIsNone(visit_volume_chart([]))

    def test_patient_picker_offers_results_and_keeps_the_choice_out_of_the_url(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        find = self.patch_service("find_patients", return_value=[_PATIENT])
        url = reverse("reports:access_by_patient")
        self.assertEqual(self.client.post(url, {"action": "find", "last_name_prefix": "Sa"}).status_code, 400)
        response = self.client.post(url, {"action": "find", "last_name_prefix": "Sa", "date_of_birth": "1958-11-02"})
        find.assert_called_once_with(self.actor, last_name_prefix="Sa", date_of_birth=date(1958, 11, 2),
                                     client_ip="127.0.0.1")
        self.assertContains(response, "Sample, Example")
        offer = offer_of(response)
        self.assertEqual(self.client.post(url, {"action": "choose", "patient_id": "9", "offer": offer}).status_code, 400)
        self.assertEqual(self.client.post(url, {"action": "choose", "patient_id": "8"}).status_code, 400)
        chosen = self.client.post(url, {"action": "choose", "patient_id": "8", "offer": offer})
        self.assertEqual(chosen.status_code, 302)
        self.assertRegex(chosen.url, r"^/reports/access-by-patient/[-\w]{24}/$")
        self.assertNotIn("8", chosen.url.rsplit("/", 2)[0])
        page = self.client.get(chosen.url)
        self.assertContains(page, "Sample, Example · 11/02/1958")
        self.assertEqual(self.client.get(url + "not-a-real-handle-value/").status_code, 404)

        rows = [{"AuditEventId": 3, "OccurredAtLocal": _AT, "Username": "synthetic_ma", "RoleCode": "MedicalAssistant",
                 "Action": "BreakGlass", "ObjectType": "BreakGlassAccess", "Outcome": "Success",
                 "BreakGlassReason": "Synthetic reason"}]
        run = self.patch_service("access_by_patient", return_value=rows)
        response = self.client.post(chosen.url, {"from_date": "2026-11-06", "to_date": "2026-12-06"})
        run.assert_called_once_with(self.actor, patient_id=8, from_date=date(2026, 11, 6), to_date=date(2026, 12, 6),
                                    client_ip="127.0.0.1")
        self.assertContains(response, "1 access event from 11/06/2026 to 12/06/2026")
        self.assertContains(response, "Synthetic reason")
        self.assertContains(response, "Medical Assistant")

    def test_access_by_user_links_patients_to_rpt6(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        patients = [{**_PATIENT, "Actions": 3, "Views": 2, "Changes": 1, "Denied": 0, "BreakGlassUses": 1,
                     "AfterHoursActions": 1, "FirstAtLocal": _AT, "LastAtLocal": _AT}]
        totals = [{"EventType": "View", "Outcome": "Success", "Actions": 2, "AfterHoursActions": 1},
                  {"EventType": "BreakGlass", "Outcome": "Success", "Actions": 1, "AfterHoursActions": 0}]
        self.patch_service("access_by_user", return_value=(patients, totals))
        response = self.client.post(reverse("reports:access_by_user"), {"staff_user_id": "12"})
        self.assertContains(response, "Lee, Jordan – Nurse opened 1 patient record in the last 30 days")
        self.assertContains(response, "<span>Emergency access</span><strong>1</strong>", html=True)
        self.assertContains(response, f'action="{reverse("reports:access_by_patient")}"')
        chosen = self.client.post(reverse("reports:access_by_patient"),
                                  {"action": "choose", "patient_id": "8", "offer": offer_of(response)})
        self.assertEqual(chosen.status_code, 302)
        response = self.client.post(reverse("reports:access_by_user"), {"staff_user_id": "SyntheticEcho"})
        self.assertContains(response, "Choose a staff member from the list.", status_code=400)
        self.assertNotContains(response, "SyntheticEcho", status_code=400)

    def test_export_confirms_then_renders_a_printable_record(self):
        find = self.patch_service("find_patients", return_value=[_PATIENT])
        url = reverse("reports:patient_export")
        found = self.client.post(url, {"action": "find", "last_name_prefix": "Sa", "date_of_birth": "1958-11-02"})
        find.assert_called_once()
        chosen = self.client.post(url, {"action": "choose", "patient_id": "8", "offer": offer_of(found)})
        confirm = self.client.get(chosen.url)
        self.assertContains(confirm, "Create printable record")
        self.assertContains(confirm, "Insurance")
        export = self.patch_service("patient_export", return_value=export_record())
        self.assertEqual(self.client.post(chosen.url, {"action": "other"}).status_code, 400)
        for received in ("9999-12-31", "1999-12-31"):
            response = self.client.post(chosen.url, {"action": "create", "request_received": received})
            self.assertContains(response, "Enter a date from 2000 to 2099.", status_code=400)
        export.assert_not_called()
        record = self.client.post(chosen.url, {"action": "create", "request_received": "2026-12-01"})
        export.assert_called_once_with(self.actor, patient_id=8, client_ip="127.0.0.1")
        for text in ("Print or save as PDF", "MRN SYN8", "respond by 12/31/2026", "Entered in error</span>: Synthetic wrong chart", "(Active)",
                     "Synthetic note", "Synthetic addendum", "J20.9", "Synthetic amendment", "Synthetic dose change"):
            self.assertContains(record, text)
        self.assertNotContains(record, "site-header")
        self.assertIn("no-store", record["Cache-Control"])

    def test_printed_history_uses_each_snapshot_drug_name(self):
        record = export_record()
        record["medications"][0]["DrugName"] = "Metformin"
        record["medication_history"] = [
            {**record["medication_history"][0], "DrugName": "Metfornin", "ChangeReason": None, "ChangedAtUtc": _AT},
            {**record["medication_history"][0], "DrugName": "Metformin", "ChangeReason": "Synthetic name corrected"},
        ]
        record["allergies"] = [{"Allergen": "Synthetic pollen", "AllergenType": "Environmental", "Reaction": "Rash",
                                "Severity": "Mild", "OnsetDate": date(2020, 4, 5), "Status": "Active",
                                "ChangeReason": None}]
        self.patch_service("find_patients", return_value=[_PATIENT])
        self.patch_service("patient_export", return_value=record)
        url = reverse("reports:patient_export")
        found = self.client.post(url, {"action": "find", "last_name_prefix": "Sa", "date_of_birth": "1958-11-02"})
        chosen = self.client.post(url, {"action": "choose", "patient_id": "8", "offer": offer_of(found)})
        page = self.client.post(chosen.url, {"action": "create"}).content.decode()
        history = page.partition("<ul>")[2].partition("</ul>")[0]
        self.assertIn("UTC: Metfornin 10 mg", history)
        self.assertIn("UTC: Metformin 10 mg", history)
        self.assertIn("Synthetic name corrected", history)
        self.assertIn("04/05/2020", page)
        self.assertIn("Recorded 12/06/2026 19:42 UTC", page)

    def test_rpt6_and_rpt9_choices_do_not_cross(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        self.patch_service("find_patients", return_value=[_PATIENT])
        found = self.client.post(reverse("reports:patient_export"),
                                 {"action": "find", "last_name_prefix": "Sa", "date_of_birth": "1958-11-02"})
        refused = self.client.post(reverse("reports:access_by_patient"),
                                   {"action": "choose", "patient_id": "8", "offer": offer_of(found)})
        self.assertEqual(refused.status_code, 400)

    def test_an_old_tab_cannot_replay_an_offer_or_handle(self):
        self.actor.role_code = Role.PRACTICE_MANAGER
        self.patch_service("find_patients", return_value=[_PATIENT])
        url = reverse("reports:access_by_patient")
        search = {"action": "find", "last_name_prefix": "Sa", "date_of_birth": "1958-11-02"}
        old_tab = offer_of(self.client.post(url, search))
        new_tab = offer_of(self.client.post(url, search))
        self.assertEqual(self.client.post(url, {"action": "choose", "patient_id": "8", "offer": old_tab}).status_code, 400)
        self.client.post(url, {"action": "find", "last_name_prefix": "S"})
        self.assertEqual(self.client.post(url, {"action": "choose", "patient_id": "8", "offer": new_tab}).status_code, 400,
                         "an invalid search clears the earlier offer")
        current = offer_of(self.client.post(url, search))
        chosen = self.client.post(url, {"action": "choose", "patient_id": "8", "offer": current})
        self.assertEqual(self.client.post(url, {"action": "choose", "patient_id": "8", "offer": current}).status_code, 400,
                         "an offer is used once")
        self.assertEqual(self.client.get(chosen.url).status_code, 200)
        self.client.get(url)  # Change patient
        self.assertEqual(self.client.get(chosen.url).status_code, 404)
        second = offer_of(self.client.post(url, search))
        replacement = self.client.post(url, {"action": "choose", "patient_id": "8", "offer": second})
        self.assertNotEqual(replacement.url, chosen.url)
        self.assertEqual(self.client.get(chosen.url).status_code, 404)

    def test_role_refusals_name_the_report(self):
        for role, name, code in ((Role.NURSE, "reports:missing_codes", "RPT-4"),
                                 (Role.BILLING, "reports:follow_up_due", "RPT-1"),
                                 (Role.PROVIDER, "reports:visit_volume", "RPT-5"),
                                 (Role.PROVIDER, "reports:access_by_patient", "RPT-6"),
                                 (Role.SYSTEM_ADMIN, "reports:access_by_user", "RPT-7"),
                                 (Role.NURSE, "reports:patient_export", "RPT-9")):
            with self.subTest(code=code):
                self.deny.reset_mock()
                self.actor.role_code = role
                self.assertEqual(self.client.post(reverse(name), {"action": "find"}).status_code, 403)
                self.deny.assert_called_once_with(self.actor, code, "127.0.0.1")
        self.actor.role_code = Role.NURSE
        self.deny.reset_mock()
        self.assertEqual(self.client.get(reverse("reports:patient_export_selected", args=["x" * 24])).status_code, 403)
        self.deny.assert_called_once_with(self.actor, "RPT-9", "127.0.0.1")


class SelectionTests(SimpleTestCase):
    def test_only_the_displayed_offer_can_choose_once_per_report(self):
        session = SessionStore()
        self.assertIsNone(selection.choose(session, "RPT-6", 8, "x" * 24))
        nonce = selection.offer(session, "RPT-6", [_PATIENT])
        self.assertIsNone(selection.choose(session, "RPT-9", 8, nonce))
        self.assertIsNone(selection.choose(session, "RPT-6", 8, None))
        self.assertIsNone(selection.choose(session, "RPT-6", 8, "x" * 24))
        handle = selection.choose(session, "RPT-6", 8, nonce)
        self.assertTrue(re.fullmatch(r"[-\w]{24}", handle))
        self.assertEqual(selection.selected_patient(session, "RPT-6", handle), (8, "Sample, Example · 11/02/1958"))
        self.assertIsNone(selection.selected_patient(session, "RPT-9", handle))
        self.assertIsNone(selection.selected_patient(session, "RPT-6", "x" * 24))
        self.assertIsNone(selection.choose(session, "RPT-6", 8, nonce), "an offer is used once")
        selection.forget(session, "RPT-6")
        self.assertIsNone(selection.selected_patient(session, "RPT-6", handle))
