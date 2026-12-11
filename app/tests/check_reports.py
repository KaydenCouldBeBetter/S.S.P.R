"""Verify the report pages through real MFA sessions, CSRF and the disposable SQL Server ledger.

The test client uses the normal URLs and runtime connections. The deploy connection only writes
synthetic fixtures and reads audit evidence. Run with DB_NAME=db_lab2_test and
config.settings.validation_local, or against another disposable db_lab2_<suffix> database.
"""

import csv
import html
import io
import os
import re
import secrets
import sys
import time
from datetime import date
from pathlib import Path
from urllib.parse import unquote_plus

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if not re.fullmatch(r"db_lab2_[a-z0-9]+", os.environ.get("DB_NAME", "")):
    sys.exit("check_reports writes synthetic fixtures and runs only on a disposable db_lab2_<suffix> database")

django.setup()

from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.db import connections  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402

REPORT_LIMIT_SECONDS = 5
visited = []


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL reports {description}")
    print(f"PASS reports {description}")


def query(sql, *params):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()] if cursor.description else []


def staff(role, password=None, **names):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"reports_test_{secrets.token_hex(8)}", role_code=role, password=password, **names,
    )


def events(actor):
    return query(
        "SELECT EventType, Outcome, ObjectType, PatientId, ObjectId, Detail "
        "FROM audit.AuditEvent WHERE StaffUserId = %s ORDER BY AuditEventId",
        actor.pk,
    )


def new_events(actor, before):
    return events(actor)[len(before):]


class Session:
    """One signed-in browser. Every URL it touches is kept for the URL privacy check."""

    def __init__(self, role):
        password = secrets.token_urlsafe(24)
        self.actor = staff(role, password)
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
        login = reverse("account_login")
        enrollment = reverse("mfa_activate_totp")
        self.client.get(login)
        result = self.post(login, login=self.actor.username, password=password)
        check(result.status_code == 302 and result.url == enrollment, f"{role} report user must enroll MFA")
        self.client.get(enrollment)
        self.post(reverse("account_reauthenticate"), password=password)
        self.client.get(enrollment)
        code = format_hotp_value(hotp_value(self.client.session["mfa.totp.secret"], int(time.time()) // 30))
        check(self.post(enrollment, code=code).status_code == 302, f"{role} enrolls MFA")

    def _record(self, url, response):
        visited.append(url)
        if response.has_header("Location"):
            visited.append(response["Location"])
        if response.get("Content-Type", "").startswith("text/html"):
            # Every link and form target the page offers, not only the URLs this test followed.
            visited.extend(html.unescape(target) for target in
                           re.findall(r'(?:href|action|src)="([^"]*)"', response.content.decode()))
        return response

    def get(self, url):
        return self._record(url, self.client.get(url))

    def post(self, url, **data):
        data["csrfmiddlewaretoken"] = self.client.cookies["csrftoken"].value
        return self._record(url, self.client.post(url, data))

    def timed_post(self, url, **data):
        started = time.monotonic()
        response = self.post(url, **data)
        return response, time.monotonic() - started


def offer_of(response):
    return html.unescape(re.search(r'name="offer" value="([^"]+)"', response.content.decode())[1])


def denied(session, url, code, description):
    before = events(session.actor)
    response = session.post(url, action="run") if url != reverse("reports:index") else session.get(url)
    # Signed-in browsers get the shell's Access denied page (spec 08 §9.7), which keeps the view's sentence.
    check(response.status_code == 403 and b"You do not have access to this report." in response.content
          and new_events(session.actor, before) == [("AccessDenied", "Denied", code, None, None, None)],
          description)


# Fixtures ------------------------------------------------------------------------------------------
clerk = staff(Role.FRONT_DESK)
provider = staff(Role.PROVIDER, first_name="Synthetic", last_name="Reportdoc", credentials="MD")
breakglass_nurse = staff(Role.NURSE)
last_name = f"=Report Fixture {secrets.token_hex(3)}"
birth_date = date(1961, 3, 4)
patient_id = query(
    "INSERT clinical.Patient (FirstName, LastName, DateOfBirth, SexAtBirth, AddressLine1, City, "
    "StateCode, PostalCode, Phone, ModifiedByStaffUserId) OUTPUT inserted.PatientId "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
    "Synthetic", last_name, birth_date, "U", "1 Example Road", "Testville", "NY", "00000", "0000000000", clerk.pk,
)[0][0]
payer_id = query("SELECT TOP (1) PayerId FROM ref.Payer ORDER BY PayerId")[0][0]
query(
    "INSERT clinical.PatientInsurance (PatientId, PayerId, MemberId, GroupNumber, SubscriberRelationship, "
    "CoverageRank, EffectiveDate, ModifiedByStaffUserId) OUTPUT inserted.InsuranceId "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
    patient_id, payer_id, "+SYN0001", " @GRP", "Self", 1, date(2020, 1, 1), clerk.pk,
)
encounter_id = query(
    "INSERT clinical.Encounter (PatientId, ProviderStaffUserId, CheckedInByStaffUserId, ModifiedByStaffUserId) "
    "OUTPUT inserted.EncounterId VALUES (%s, %s, %s, %s)",
    patient_id, provider.pk, clerk.pk, clerk.pk,
)[0][0]
query(
    "INSERT clinical.Problem (PatientId, DiagnosisCode, ModifiedByStaffUserId) OUTPUT inserted.ProblemId "
    "VALUES (%s, %s, %s)", patient_id, "I10", clerk.pk,
)
query(
    "INSERT clinical.Vitals (EncounterId, SystolicMmHg, DiastolicMmHg, TakenByStaffUserId, ModifiedByStaffUserId) "
    "OUTPUT inserted.VitalsId VALUES (%s, %s, %s, %s, %s)", encounter_id, 182, 110, breakglass_nurse.pk,
    breakglass_nurse.pk,
)
follow_up_name = f"Followup Fixture {secrets.token_hex(3)}"
follow_up_id = query(
    "INSERT clinical.Patient (FirstName, LastName, DateOfBirth, SexAtBirth, AddressLine1, City, "
    "StateCode, PostalCode, Phone, ModifiedByStaffUserId) OUTPUT inserted.PatientId "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
    "Synthetic", follow_up_name, date(1971, 7, 22), "U", "2 Example Road", "Testville", "NY", "00000", "0000000000",
    clerk.pk,
)[0][0]
query(
    "INSERT clinical.Problem (PatientId, DiagnosisCode, ModifiedByStaffUserId) OUTPUT inserted.ProblemId "
    "VALUES (%s, %s, %s)", follow_up_id, "I10", clerk.pk,
)
with connections["rt_nurse"].cursor() as cursor:
    cursor.execute(
        "EXEC api.usp_BreakGlass_Start @ActingUserId = %s, @PatientId = %s, @Reason = %s;",
        (breakglass_nurse.pk, patient_id, "Synthetic unresponsive patient reason"),
    )
private_values = (last_name, birth_date.isoformat(), birth_date.strftime("%m/%d/%Y"), "Report Fixture",
                  follow_up_name, "Followup", "1971-07-22")

index = reverse("reports:index")
billing_url = reverse("reports:billing_encounters")
events_url = reverse("reports:security_events")

# Billing: RPT-3 and the CSV -----------------------------------------------------------------------
billing = Session(Role.BILLING)
home = billing.get("/")
check(home.status_code == 302 and home.url == index, "Billing lands on Reports")
listing = billing.get(index)
check(listing.status_code == 200 and b"Encounters for billing" in listing.content
      and b"Security events" not in listing.content and "no-store" in listing["Cache-Control"],
      "Billing's index lists only RPT-3 on an uncached page")
before = events(billing.actor)
page = billing.get(billing_url)
check(page.status_code == 200 and b'name="provider_id"' in page.content and b"Reportdoc, Synthetic, MD" in page.content
      and new_events(billing.actor, before) == [], "the filter page lists providers and writes no report row")
check(billing.client.post(billing_url, {"action": "run"}).status_code == 403
      and new_events(billing.actor, before) == [], "Run report requires CSRF")
result, elapsed = billing.timed_post(billing_url, action="run", provider_id=provider.pk)
logged = new_events(billing.actor, before)
check(result.status_code == 200 and last_name.encode() in result.content and b"+SYN0001" in result.content
      and b"Reportdoc" in result.content and reverse("patients:open_chart").encode() not in result.content,
      "Billing sees the encounter, plan and plain patient name")
check(len(logged) == 1 and logged[0][:5] == ("ReportRun", "Success", "RPT-3", None, None)
      and logged[0][5].endswith(f"; provider={provider.pk}") and last_name not in logged[0][5],
      "RPT-3 writes one ReportRun with non-identifying filters")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-3 page under five seconds ({elapsed:.3f} s)")

before = events(billing.actor)
download, elapsed = billing.timed_post(billing_url, action="csv", provider_id=provider.pk)
rows = list(csv.reader(io.StringIO(download.content.decode())))
check(download.status_code == 200 and download["Content-Type"] == "text/csv; charset=utf-8"
      and re.fullmatch(r'attachment; filename="billing-encounters\.csv"', download["Content-Disposition"])
      and "no-store" in download["Cache-Control"], "the CSV is a private, uncached attachment")
check(rows[0][:3] == ["Visit date", "Encounter", "Last name"] and len(rows) == 2
      and rows[1][1] == str(encounter_id) and rows[1][2] == "'" + last_name
      and rows[1][6] == "'+SYN0001" and rows[1][7] == "' @GRP",
      "the CSV holds the fixture row and neutralizes formula cells")
logged = new_events(billing.actor, before)
check(len(logged) == 1 and logged[0][:5] == ("Export", "Success", "RPT-3", None, None)
      and re.fullmatch(rf"from=\d{{4}}-\d\d-\d\d; to=\d{{4}}-\d\d-\d\d; provider={provider.pk}; format=csv",
                       logged[0][5])
      and last_name not in logged[0][5],
      "the CSV comes from one RPT-3 call audited as Export, with filters only")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-3 CSV under five seconds ({elapsed:.3f} s)")
denied(billing, events_url, "RPT-8", "Billing is refused RPT-8 with one AccessDenied row")

# Clinical and front desk roles are refused the billing and index pages ----------------------------
nurse = Session(Role.NURSE)
denied(nurse, billing_url, "RPT-3", "a Nurse is refused RPT-3 before any report runs")
before = events(nurse.actor)
for data in ({"action": "run"}, {"action": "run", "csrfmiddlewaretoken": "x" * 64}):
    refused = nurse._record(billing_url, nurse.client.post(billing_url, data))
    check(refused.status_code == 403 and b"You do not have access to this report." in refused.content,
          "a wrong-role POST without a valid CSRF token is still refused by role")
check(new_events(nurse.actor, before) == [("AccessDenied", "Denied", "RPT-3", None, None, None)] * 2,
      "each wrong-role POST without a valid CSRF token is ledgered")
check(not any(row[0] == "ReportRun" for row in events(nurse.actor)), "the refused Nurse ran no report")
front_desk = Session(Role.FRONT_DESK)
denied(front_desk, index, "Reports", "Front Desk has no reports and is refused the index")

# RPT-8 for the Practice Manager and the System Admin ----------------------------------------------
manager = Session(Role.PRACTICE_MANAGER)
check(manager.get("/").url == index, "the Practice Manager lands on Reports")
listing = manager.get(index)
check(b"Security events" in listing.content and b"Encounters for billing" not in listing.content,
      "the Practice Manager's index lists RPT-8 and not RPT-3")
before = events(manager.actor)
result, elapsed = manager.timed_post(events_url, action="run", event_type="BreakGlass")
check(result.status_code == 200 and f"Synthetic {last_name}".encode() in result.content
      and b"Synthetic unresponsive patient reason" in result.content,
      "the Practice Manager sees the emergency access patient and reason")
logged = new_events(manager.actor, before)
check(len(logged) == 1 and logged[0][:5] == ("ReportRun", "Success", "RPT-8", None, None)
      and re.fullmatch(r"from=\d{4}-\d\d-\d\d; to=\d{4}-\d\d-\d\d; type=BreakGlass", logged[0][5]),
      "RPT-8 writes one ReportRun with the event type and dates only")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-8 page under five seconds ({elapsed:.3f} s)")
denied(manager, billing_url, "RPT-3", "the Practice Manager is refused RPT-3")

admin = Session(Role.SYSTEM_ADMIN)
check(admin.get("/").url == reverse("staff_admin_accounts"), "the System Admin still lands on Accounts")
accounts_page = admin.get(reverse("staff_admin_accounts"))
check(events_url.encode() in accounts_page.content, "the Accounts navigation links to Security events")
before = events(admin.actor)
result, elapsed = admin.timed_post(events_url, action="run", event_type="BreakGlass")
check(result.status_code == 200 and b"Patient details hidden for your role" in result.content
      and last_name.encode() not in result.content
      and b"Synthetic unresponsive patient reason" not in result.content,
      "the System Admin sees emergency access without the patient or reason")
check([row[:3] for row in new_events(admin.actor, before)] == [("ReportRun", "Success", "RPT-8")],
      "the System Admin's run is recorded once")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-8 System Admin page under five seconds ({elapsed:.3f} s)")
denied(admin, billing_url, "RPT-3", "the System Admin is refused RPT-3")
before = events(admin.actor)
check(admin.post(events_url, action="run", from_date="2026-12-05", to_date="2026-12-01").status_code == 400
      and new_events(admin.actor, before) == [], "backwards dates are refused before SQL")

# Clinical lists: RPT-1, RPT-2 and RPT-4 ---------------------------------------------------------------
chart_open = reverse("patients:open_chart").encode()
listing = nurse.get(index)
check(all(title in listing.content for title in (b"Follow-up due", b"Blood pressure above goal"))
      and b"Signed visits missing codes" not in listing.content, "the Nurse's index lists RPT-1 and RPT-2 only")
before = events(nurse.actor)
result, elapsed = nurse.timed_post(reverse("reports:follow_up_due"), action="run", diagnosis_code="i10")
logged = new_events(nurse.actor, before)
check(result.status_code == 200 and follow_up_name.encode() in result.content and chart_open in result.content
      and last_name.encode() not in result.content,
      "RPT-1 lists the chronic patient with no visit and links the chart, not the recently seen one")
check(len(logged) == 1 and logged[0][:5] == ("ReportRun", "Success", "RPT-1", None, None)
      and logged[0][5] == "months=6; code=I10; provider=any", "RPT-1 records its filters once")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-1 page under five seconds ({elapsed:.3f} s)")
before = events(nurse.actor)
result, elapsed = nurse.timed_post(reverse("reports:blood_pressure"), action="run",
                                   goal_systolic=140, goal_diastolic=90, provider_id=provider.pk)
check(result.status_code == 200 and last_name.encode() in result.content and b"sys +42 \xc2\xb7 dia +20" in result.content
      and [row[:3] for row in new_events(nurse.actor, before)] == [("ReportRun", "Success", "RPT-2")],
      "RPT-2 shows the reading above 140/90 and records one run")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-2 page under five seconds ({elapsed:.3f} s)")
denied(nurse, reverse("reports:missing_codes"), "RPT-4", "a Nurse is refused RPT-4")
denied(nurse, reverse("reports:patient_export"), "RPT-9", "a Nurse is refused RPT-9")
denied(billing, reverse("reports:follow_up_due"), "RPT-1", "Billing is refused RPT-1")

query(
    "UPDATE clinical.Encounter SET Status = 'Signed', SignedAt = SYSUTCDATETIME(), SignedByStaffUserId = %s "
    "OUTPUT inserted.EncounterId WHERE EncounterId = %s", provider.pk, encounter_id,
)
doctor = Session(Role.PROVIDER)
listing = doctor.get(index)
check(all(title in listing.content for title in (b"Follow-up due", b"Blood pressure above goal",
                                                   b"Signed visits missing codes", b"Export a patient"))
      and b"Encounters for billing" not in listing.content, "the Provider's index lists RPT-1, 2, 4 and 9")
before = events(doctor.actor)
result, elapsed = doctor.timed_post(reverse("reports:missing_codes"), action="run", provider_id=provider.pk)
check(result.status_code == 200 and last_name.encode() in result.content and chart_open in result.content
      and [row[:3] for row in new_events(doctor.actor, before)] == [("ReportRun", "Success", "RPT-4")],
      "RPT-4 lists the signed visit without codes and links the chart for a Provider")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-4 page under five seconds ({elapsed:.3f} s)")
result = billing.post(reverse("reports:missing_codes"), action="run", provider_id=provider.pk)
check(result.status_code == 200 and last_name.encode() in result.content and chart_open not in result.content,
      "Billing sees RPT-4 with plain names")
denied(doctor, reverse("reports:visit_volume"), "RPT-5", "a Provider is refused RPT-5")

# Practice Manager: RPT-5, RPT-6, RPT-7 and RPT-9 -------------------------------------------------------
before = events(manager.actor)
result, elapsed = manager.timed_post(reverse("reports:visit_volume"), action="run", provider_id=provider.pk)
check(result.status_code == 200 and b"<svg" in result.content and b"Reportdoc" in result.content
      and b"New patients were 100% of visits" in result.content and last_name.encode() not in result.content,
      "RPT-5 shows the bar chart and table with no patient identifiers")
check([row[:3] for row in new_events(manager.actor, before)] == [("ReportRun", "Success", "RPT-5")],
      "RPT-5 records one run")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-5 page under five seconds ({elapsed:.3f} s)")

access_url = reverse("reports:access_by_patient")
before = events(manager.actor)
found = manager.post(access_url, action="find", last_name_prefix=last_name, date_of_birth=birth_date.isoformat())
check(found.status_code == 200 and last_name.encode() in found.content
      and new_events(manager.actor, before) == [("Search", "Success", "PatientLookup", None, None, "results=1")],
      "the Practice Manager finds the patient by name and birth date through the audited lookup")
offer = offer_of(found)
check(manager.post(access_url, action="choose", patient_id=follow_up_id).status_code == 400
      and manager.post(access_url, action="choose", offer=offer[:-2] + "!!").status_code == 400,
      "a patient without a live offer from the lookup cannot be chosen")
check(re.fullmatch(r"[-\w]{24}", offer) and last_name not in offer and birth_date.strftime("%m/%d/%Y") not in offer,
      "the page carries only a random offer ID, not the patient's name or birth date")
chosen = manager.post(access_url, action="choose", offer=offer)
check(chosen.status_code == 302 and re.fullmatch(r"/reports/access-by-patient/[-\w]{24}/", chosen.url),
      "the chosen patient travels as an opaque session handle")
before = events(manager.actor)
result, elapsed = manager.timed_post(chosen.url, action="run")
logged = new_events(manager.actor, before)
check(result.status_code == 200 and b"Synthetic unresponsive patient reason" in result.content
      and breakglass_nurse.username.encode() in result.content, "RPT-6 shows who opened the record and why")
check(len(logged) == 1 and logged[0][:4] == ("ReportRun", "Success", "RPT-6", patient_id),
      "RPT-6 records the review with the patient")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-6 page under five seconds ({elapsed:.3f} s)")
replayed = manager.post(access_url, action="choose", offer=offer)
check(replayed.status_code == 400 and last_name.encode() not in replayed.content
      and manager.get(chosen.url).status_code == 200,
      "a used offer is refused without patient data and the earlier choice stands")

# A second authorized session cannot reuse the first session's handle or offer.
other_manager = Session(Role.PRACTICE_MANAGER)
other_manager.get(index)
before = events(other_manager.actor)
check(other_manager.get(chosen.url).status_code == 404
      and other_manager.post(chosen.url, action="run").status_code == 404
      and new_events(other_manager.actor, before) == [],
      "another Practice Manager session cannot use this session's patient handle, and nothing is run")
replayed_offer = offer_of(manager.post(access_url, action="find", last_name_prefix=last_name,
                                       date_of_birth=birth_date.isoformat()))
check(other_manager.post(access_url, action="choose", offer=replayed_offer).status_code == 400,
      "another session cannot choose with this session's offer")
chosen = manager.post(access_url, action="choose", offer=replayed_offer)
check(chosen.status_code == 302, "the other session's attempt does not use up the offer")
manager.get(access_url)
check(manager.get(chosen.url).status_code == 200, "opening the search page does not retire the handle")
check(manager.client.post(access_url, {"action": "change"}).status_code == 403
      and manager.get(chosen.url).status_code == 200, "Change patient requires CSRF")
changed = manager.post(access_url, action="change", handle=chosen.url.rstrip("/").rsplit("/", 1)[1])
check(changed.status_code == 302 and changed.url == access_url and manager.get(chosen.url).status_code == 404,
      "Change patient retires the old handle")

before = events(manager.actor)
result, elapsed = manager.timed_post(reverse("reports:access_by_user"), action="run", staff_user_id=breakglass_nurse.pk)
logged = new_events(manager.actor, before)
check(result.status_code == 200 and last_name.encode() in result.content
      and b"<span>Emergency access</span><strong>1</strong>" in result.content,
      "RPT-7 lists the patient the user opened with the emergency access count")
check(len(logged) == 1 and logged[0][:5] == ("ReportRun", "Success", "RPT-7", None, breakglass_nurse.pk),
      "RPT-7 records the run with the staff member reviewed")
check(elapsed < REPORT_LIMIT_SECONDS, f"RPT-7 page under five seconds ({elapsed:.3f} s)")
linked = manager.post(access_url, action="choose", offer=offer_of(result))
check(linked.status_code == 302 and linked.url.startswith("/reports/access-by-patient/"),
      "a patient name on RPT-7 opens RPT-6 for that patient")


def export_record(session, description):
    export_url = reverse("reports:patient_export")
    found = session.post(export_url, action="find", last_name_prefix=last_name, date_of_birth=birth_date.isoformat())
    selected = session.post(export_url, action="choose", offer=offer_of(found))
    confirm = session.get(selected.url)
    before = events(session.actor)
    record, elapsed = session.timed_post(selected.url, action="create", request_received=date.today().isoformat())
    logged = new_events(session.actor, before)
    check(confirm.status_code == 200 and b"Create printable record" in confirm.content
          and record.status_code == 200 and b"Print or save as PDF" in record.content
          and last_name.encode() in record.content and b"+SYN0001" not in record.content
          and "no-store" in record["Cache-Control"], f"{description} gets a printable record without insurance")
    check(logged == [("Export", "Success", "RPT-9", patient_id, patient_id, None)],
          f"{description}'s export writes one Export row naming the patient")
    check(elapsed < REPORT_LIMIT_SECONDS, f"{description}'s RPT-9 record under five seconds ({elapsed:.3f} s)")


export_record(manager, "the Practice Manager")
export_record(doctor, "the Provider")
check(any(row[:3] == ("Search", "Success", "Patient") for row in events(doctor.actor)),
      "the Provider chose the patient through the audited patient search")

patient_ids = re.compile(rf"(?<![-\w])({patient_id}|{follow_up_id})(?![-\w])")
decoded = [unquote_plus(url) for url in visited]
check(decoded and not any(value in url for url in decoded for value in private_values)
      and not any(patient_ids.search(url) for url in decoded),
      f"no patient name, birth date or ID appears in any of {len(visited)} visited, link or form URLs")
