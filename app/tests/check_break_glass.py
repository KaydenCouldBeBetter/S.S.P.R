"""Verify the emergency access pages through real MFA sessions, CSRF and the disposable SQL Server ledger.

The test client uses the normal URLs and runtime connections. The deploy connection only writes
synthetic fixtures and reads ledger evidence. Run with DB_NAME=db_lab2_test and
config.settings.validation_local, or against another disposable db_lab2_<suffix> database.
Contract: docs/break-glass.md.
Enke might ask how we know a Provider or Billing user is refused. Each is signed in with real MFA, sent three
requests (one with a bad CSRF token), and the ledger must show exactly three patient-free AccessDenied rows.
"""

import html
import os
import re
import secrets
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote_plus

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if not re.fullmatch(r"db_lab2_[a-z0-9]+", os.environ.get("DB_NAME", "")) or os.environ["DB_NAME"] == "db_lab2_clin":
    sys.exit("check_break_glass writes synthetic fixtures and runs only on a disposable db_lab2_<suffix> database")

django.setup()

from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.db import connections  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402
from patients.models import BreakGlassHold  # noqa: E402

visited = []


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL break-glass {description}")
    print(f"PASS break-glass {description}")


def query(sql, *params):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()] if cursor.description else []


def staff(role, password=None):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"break_glass_test_{secrets.token_hex(8)}", role_code=role, password=password,
    )


def events(actor):
    return query(
        "SELECT EventType, Outcome, ObjectType, PatientId, ObjectId, Detail "
        "FROM audit.AuditEvent WHERE StaffUserId = %s ORDER BY AuditEventId",
        actor.pk,
    )


def new_events(actor, before):
    return events(actor)[len(before):]


def entries(actor):
    return query(
        "SELECT BreakGlassId, PatientId, Reason, StartedAtUtc, ExpiresAtUtc "
        "FROM audit.BreakGlassAccess WHERE StaffUserId = %s ORDER BY BreakGlassId",
        actor.pk,
    )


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
        check(result.status_code == 302 and result.url == enrollment, f"{role} test user must enroll MFA")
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
            visited.extend(html.unescape(target) for target in
                           re.findall(r'(?:href|action|src)="([^"]*)"', response.content.decode()))
        return response

    def get(self, url):
        return self._record(url, self.client.get(url))

    def post(self, url, **data):
        data["csrfmiddlewaretoken"] = self.client.cookies["csrftoken"].value
        return self._record(url, self.client.post(url, data))

    def set_active(self, handle, patient_id, break_glass_id, hold=True, started=None):
        if hold:
            BreakGlassHold.objects.using("deploy").update_or_create(
                break_glass_id=break_glass_id, defaults={"staff_user_id": self.actor.pk, "ended_at": None},
            )
        session = self.client.session
        session["break_glass_active"] = {"handle": handle, "patient_id": patient_id, "label": "Fixture",
                                         "break_glass_id": break_glass_id}
        if started is not None:
            # A real start stores its start time in the session entry (break_glass_session.start).
            session["break_glass_active"]["started"] = started
        session.save()
        return reverse("patients:break_glass_chart", args=[handle])


def start(session, patient_name, patient=None):
    """Search, choose and submit a reason. Returns the reason-page and final responses."""
    session.get(reverse("patients:break_glass"))
    found = session.post(reverse("patients:break_glass"), last_name_prefix=patient_name)
    check(found.status_code == 200 and patient_name.encode() in found.content, "the search lists the fixture patient")
    chosen = session.post(reverse("patients:break_glass_select"), patient_id=patient or patient_id)
    check(chosen.status_code == 302, "choosing a listed patient redirects to the reason page")
    return chosen.url, lambda text: session.post(chosen.url, reason=text)


# Fixtures ------------------------------------------------------------------------------------------
clerk = staff(Role.FRONT_DESK)
provider = staff(Role.PROVIDER)
last_name = f"Emergency Fixture {secrets.token_hex(3)}"
other_last_name = f"Other Fixture {secrets.token_hex(3)}"
birth_date = date(1962, 5, 6)


def make_patient(name):
    return query(
        "INSERT clinical.Patient (FirstName, LastName, DateOfBirth, SexAtBirth, AddressLine1, City, "
        "StateCode, PostalCode, Phone, ModifiedByStaffUserId) OUTPUT inserted.PatientId "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        "Synthetic", name, birth_date, "U", "1 Example Road", "Testville", "NY", "00000", "0000000000", clerk.pk,
    )[0][0]


patient_id = make_patient(last_name)
other_patient_id = make_patient(other_last_name)
encounter_id = query(
    "INSERT clinical.Encounter (PatientId, ProviderStaffUserId, CheckedInByStaffUserId, ModifiedByStaffUserId) "
    "OUTPUT inserted.EncounterId VALUES (%s, %s, %s, %s)",
    patient_id, provider.pk, clerk.pk, clerk.pk,
)[0][0]
query("INSERT clinical.EncounterNote (EncounterId, NoteText, Assessment, PlanText, ModifiedByStaffUserId) "
      "VALUES (%s, %s, %s, %s, %s)", encounter_id, "Synthetic note body", "Synthetic assessment", "Synthetic plan",
      provider.pk)
query("INSERT clinical.EncounterAddendum (EncounterId, AddendumText, CreatedByStaffUserId) VALUES (%s, %s, %s)",
      encounter_id, "Synthetic addendum text", provider.pk)
query("INSERT clinical.Problem (PatientId, DiagnosisCode, ModifiedByStaffUserId) VALUES (%s, %s, %s)",
      patient_id, "I10", clerk.pk)
query("INSERT clinical.Allergy (PatientId, Allergen, AllergenType, Reaction, Severity, ModifiedByStaffUserId) "
      "VALUES (%s, %s, %s, %s, %s, %s)", patient_id, "Synthetic penicillin", "Drug", "Hives", "Severe", clerk.pk)
query("INSERT clinical.Medication (PatientId, DrugName, DoseAmount, DoseUnit, Route, Frequency, "
      "ModifiedByStaffUserId) VALUES (%s, %s, %s, %s, %s, %s, %s)",
      patient_id, "Synthetic lisinopril", 10, "mg", "Oral", "Daily", clerk.pk)
query("INSERT clinical.Vitals (EncounterId, SystolicMmHg, DiastolicMmHg, TakenByStaffUserId, ModifiedByStaffUserId) "
      "VALUES (%s, %s, %s, %s, %s)", encounter_id, 182, 110, clerk.pk, clerk.pk)

home = reverse("patients:break_glass")
reason = f"Synthetic emergency {secrets.token_hex(4)}: patient unresponsive, provider unavailable"
private_values = (last_name, other_last_name, birth_date.isoformat(), birth_date.strftime("%m/%d/%Y"), reason)

# Nurse: the whole flow ---------------------------------------------------------------------------------
nurse = Session(Role.NURSE)
before = events(nurse.actor)
page = nurse.get(home)
check(page.status_code == 200 and b"Emergency access" in page.content and b"Sign out" in page.content
      and b'<meta name="referrer" content="same-origin">' in page.content
      and b"no-referrer" not in page.content and "no-store" in page["Cache-Control"],
      "the Nurse's page uses the staff layout with Sign out, a same-origin referrer policy and no caching")
check(nurse.client.post(home, {"last_name_prefix": last_name}).status_code == 403,
      "a search without a CSRF token is refused")
reason_url, submit = start(nurse, last_name)
check(re.fullmatch(r"/patients/break-glass/[A-Za-z0-9_-]{24}/", reason_url), "the reason page address is an opaque handle")
reason_page = nurse.get(reason_url)
check(reason_page.status_code == 200 and last_name.upper().encode() in reason_page.content.upper()
      and b"no-referrer" not in reason_page.content, "the reason page names the patient to confirm")
check([row[:3] for row in new_events(nurse.actor, before)] == [("Search", "Success", "Patient")]
      and entries(nurse.actor) == [], "searching writes one Search row and no break-glass entry")

for bad, description in (("", "an empty reason"), ("urgent", "a six-character reason"), ("x" * 401, "a 401-character reason")):
    refused = submit(bad)
    check(refused.status_code == 400 and entries(nurse.actor) == []
          and len(new_events(nurse.actor, before)) == 1, f"{description} is refused with no ledger entry")

started = submit(f"  {reason}  ")
logged = new_events(nurse.actor, before)
ledger = entries(nurse.actor)
check(started.status_code == 302 and len(ledger) == 1 and ledger[0][1] == patient_id and ledger[0][2] == reason
      and timedelta(hours=3, minutes=59) < ledger[0][4] - ledger[0][3] <= timedelta(hours=4),
      "a valid reason writes one ledger entry with the trimmed reason and a four-hour expiry")
check(logged[-1] == ("BreakGlass", "Success", "BreakGlassAccess", patient_id, ledger[0][0], None),
      "the entry's audit row names the patient and the entry, with no Detail")
chart_url = started.url
check(BreakGlassHold.objects.using("deploy").filter(
    pk=ledger[0][0], staff_user_id=nurse.actor.pk, ended_at__isnull=True).exists(),
    "starting access opens one server-side hold for the entry and the user")
check(re.fullmatch(r"/patients/break-glass/[A-Za-z0-9_-]{24}/chart/", chart_url) and reason_url not in chart_url
      and nurse.get(reason_url).status_code == 404, "the chart address is a new handle and the reason handle is spent")

before_chart = events(nurse.actor)
chart = nurse.get(chart_url)
body = chart.content.decode()
check(chart.status_code == 200 and "no-store" in chart["Cache-Control"]
      and all(text in body for text in (last_name.upper(), "Synthetic penicillin", "Synthetic lisinopril", "I10",
                                        "182/110", "Synthetic note body", "Synthetic assessment", "Synthetic plan",
                                        "Synthetic addendum text", "Emergency access active", "Sign out",
                                        "End emergency access")),
      "the chart shows the allergy, medication, problem, vitals, note, addendum and the emergency banner")
check(b"no-referrer" not in chart.content and b'content="same-origin"' in chart.content
      and b"Insurance" not in chart.content, "the chart page has a same-origin referrer policy and no insurance")
check(new_events(nurse.actor, before_chart) == [("View", "Success", "BreakGlassChart", patient_id, ledger[0][0], None)],
      "one chart load writes one View row naming the patient and the entry")
nurse.get(chart_url)
check(len(new_events(nurse.actor, before_chart)) == 2, "a reload is its own View row")

def ended_page(response):
    """The 10d page: ended copy and no patient identifiers (spec 08 §9.2)."""
    return (b"Emergency access ended" in response.content and b"The chart is closed." in response.content
            and last_name.encode() not in response.content and last_name.upper().encode() not in response.content)


# Another user cannot reuse the entry, nor can the same user for another patient -------------------------
nurse_two = Session(Role.NURSE)
before_two = events(nurse_two.actor)
borrowed = nurse_two.get(nurse_two.set_active("borrowedHandle00000000000", patient_id, ledger[0][0], hold=False))
check(borrowed.status_code == 403 and ended_page(borrowed)
      and new_events(nurse_two.actor, before_two) == [],
      "another user's entry has no hold for them and is refused before any chart read")
check(nurse_two.get(reverse("patients:break_glass_chart", args=["borrowedHandle00000000000"])).status_code == 404,
      "a refused entry is dropped from the session")
before = events(nurse.actor)
swapped = nurse.get(nurse.set_active("otherPatientHandle0000000", other_patient_id, ledger[0][0]))
check(swapped.status_code == 403 and new_events(nurse.actor, before) == [
    ("AccessDenied", "Denied", "BreakGlass_GetChart", other_patient_id, ledger[0][0], None)],
    "the entry does not open a different patient")

# Expired entry --------------------------------------------------------------------------------------------
expired_id = query(
    "INSERT audit.BreakGlassAccess (StaffUserId, PatientId, Reason, StartedAtUtc, ExpiresAtUtc) "
    "OUTPUT inserted.BreakGlassId VALUES (%s, %s, N'Synthetic expired grant', "
    "DATEADD(hour, -5, SYSUTCDATETIME()), DATEADD(hour, -1, SYSUTCDATETIME()))", nurse.actor.pk, patient_id,
)[0][0]
before = events(nurse.actor)
late = nurse.get(nurse.set_active("expiredHandle00000000000", patient_id, expired_id, started=time.time() - 5 * 3600))
check(late.status_code == 403 and ended_page(late) and b"(4 hours)" in late.content
      and new_events(nurse.actor, before) == [("AccessDenied", "Denied", "BreakGlass_GetChart", patient_id,
                                                expired_id, None)],
      "an expired entry shows that access has ended and is ledgered")

# Ending access ----------------------------------------------------------------------------------------------
live_url = nurse.set_active("liveHandle0000000000000", patient_id, ledger[0][0])
stale_slot = dict(nurse.client.session["break_glass_active"])
before = events(nurse.actor)
ended = nurse.post(live_url.replace("chart/", "end/"))
check(ended.status_code == 302 and ended.url == reverse("patients:break_glass_ended")
      and b"You ended emergency access" in nurse.get(ended.url).content and nurse.get(live_url).status_code == 404
      and new_events(nurse.actor, before) == []
      and BreakGlassHold.objects.using("deploy").get(pk=ledger[0][0]).ended_at is not None,
      "ending access closes the server-side hold, drops the page's hold on the session and writes no ledger row")
# A slow request that loaded the session before the end saves its older copy back over the whole session.
resurrected = nurse.client.session
resurrected["break_glass_active"] = stale_slot
resurrected.save()
check(nurse.client.session.get("break_glass_active") == stale_slot, "the stale session copy is back in the session store")
before = events(nurse.actor)
refused_again = nurse.get(live_url)
check(refused_again.status_code == 403 and ended_page(refused_again)
      and new_events(nurse.actor, before) == [] and "break_glass_active" not in nurse.client.session,
      "a stale session save cannot bring an ended grant back: the chart is refused with no read")

# Medical Assistant ---------------------------------------------------------------------------------------------
assistant = Session(Role.MEDICAL_ASSISTANT)
before = events(assistant.actor)
_, submit = start(assistant, last_name)
done = submit(reason + " (MA)")
ma_entries = entries(assistant.actor)
check(done.status_code == 302 and len(ma_entries) == 1 and assistant.get(done.url).status_code == 200
      and [row[:3] for row in new_events(assistant.actor, before)] == [
          ("Search", "Success", "Patient"), ("BreakGlass", "Success", "BreakGlassAccess"),
          ("View", "Success", "BreakGlassChart")],
      "a Medical Assistant can start access and read the chart, with the same three rows")

# A second start ends the first hold in the database, whatever the session remembers ---------------------------
first_entry = ma_entries[0][0]
_, submit_again = start(assistant, other_last_name, other_patient_id)
again = submit_again(reason + " (second)")
open_now = [row.break_glass_id for row in BreakGlassHold.objects.using("deploy").filter(
    staff_user_id=assistant.actor.pk, ended_at__isnull=True)]
check(again.status_code == 302 and len(open_now) == 1 and open_now[0] != first_entry
      and BreakGlassHold.objects.using("deploy").get(pk=first_entry).ended_at is not None,
      "a second start leaves exactly one open hold for the user and ends the first")

# Signing out ends the session and with it the page's hold on the entry -----------------------------------------
before = events(assistant.actor)
assistant.post(reverse("account_logout"))
after_logout = assistant.get(done.url)
check(not BreakGlassHold.objects.using("deploy").filter(staff_user_id=assistant.actor.pk, ended_at__isnull=True).exists(),
      "signing out ends the user's open holds")
check(after_logout.status_code == 302 and after_logout.url.startswith(reverse("account_login"))
      and [row[0] for row in new_events(assistant.actor, before)] == ["SignOut"],
      "after sign-out the emergency chart address sends the browser to sign-in and reads nothing")

# Other roles are refused ---------------------------------------------------------------------------------------
for role in (Role.PROVIDER, Role.FRONT_DESK, Role.BILLING, Role.PRACTICE_MANAGER, Role.SYSTEM_ADMIN):
    other = Session(role)
    before = events(other.actor)
    first = other.get(home)
    second = other.client.post(home, {"last_name_prefix": "Emergency", "csrfmiddlewaretoken": "x" * 64})
    third = other.client.get(reverse("patients:break_glass_chart", args=["abcdefghijklmnopqrstuvwx"]))
    check(all(r.status_code == 403 and b"You do not have access to emergency access." in r.content
              for r in (first, second, third))
          and new_events(other.actor, before) == [("AccessDenied", "Denied", "BreakGlass", None, None, None)] * 3
          and entries(other.actor) == [], f"{role} is refused three times with three patient-free ledger rows")

# Reports --------------------------------------------------------------------------------------------------------
manager = Session(Role.PRACTICE_MANAGER)
shown = manager.post(reverse("reports:security_events"), action="run", event_type="BreakGlass")
check(shown.status_code == 200 and reason.encode() in shown.content and last_name.encode() in shown.content,
      "the Practice Manager sees the reason and patient on Security events")
admin = Session(Role.SYSTEM_ADMIN)
hidden = admin.post(reverse("reports:security_events"), action="run", event_type="BreakGlass")
check(hidden.status_code == 200 and reason.encode() not in hidden.content and last_name.encode() not in hidden.content,
      "the System Admin sees the events without the reason or patient")

# Privacy and ledger hygiene -------------------------------------------------------------------------------------
for actor in (nurse.actor, nurse_two.actor, assistant.actor):
    check(all(row[5] is None if row[0] != "Search" else re.fullmatch(r"results=\d+", row[5]) for row in events(actor)),
          "audit Detail is empty for emergency access, and a search holds only its result count")
patient_ids = re.compile(rf"(?<![-\w])({patient_id}|{other_patient_id})(?![-\w])")
decoded = [unquote_plus(url) for url in visited]
check(decoded and not any(value in url for url in decoded for value in private_values)
      and not any(patient_ids.search(url) for url in decoded),
      f"no patient name, birth date, ID or reason appears in any of {len(visited)} visited, link or form URLs")
