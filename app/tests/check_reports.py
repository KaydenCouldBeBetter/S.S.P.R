"""Verify the report pages through real MFA sessions, CSRF and the disposable SQL Server ledger.

The test client uses the normal URLs and runtime connections. The deploy connection only writes
synthetic fixtures and reads audit evidence. Run with DB_NAME=db_lab2_test and
config.settings.validation_local, or against another disposable db_lab2_<suffix> database.
"""

import csv
import io
import os
import re
import secrets
import sys
import time
from datetime import date
from pathlib import Path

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


def denied(session, url, code, description):
    before = events(session.actor)
    response = session.post(url, action="run") if url != reverse("reports:index") else session.get(url)
    check(response.status_code == 403 and response.content == b"You do not have access to this report."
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
with connections["rt_nurse"].cursor() as cursor:
    cursor.execute(
        "EXEC api.usp_BreakGlass_Start @ActingUserId = %s, @PatientId = %s, @Reason = %s;",
        (breakglass_nurse.pk, patient_id, "Synthetic unresponsive patient reason"),
    )
private_values = (last_name, birth_date.isoformat(), birth_date.strftime("%m/%d/%Y"), "Report Fixture")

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
    check(refused.status_code == 403 and refused.content == b"You do not have access to this report.",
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

check(visited and not any(value in url for url in visited for value in (*private_values, str(patient_id))),
      f"no patient name, birth date or ID appears in any of {len(visited)} URLs")
