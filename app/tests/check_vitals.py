"""Verify US-11 service calls with real SQL Server roles and synthetic data."""

import os
import re
import secrets
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_vitals writes synthetic fixtures and runs only with DB_NAME=db_lab2_test")

django.setup()

from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.contrib.sessions.models import Session  # noqa: E402
from django.db import connections  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402
from clinical import vitals  # noqa: E402


def check(condition, description):
    if not condition:
        sys.exit(f"FAIL vitals {description}")
    print(f"PASS vitals {description}")


def query(sql, *params):
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        return [tuple(row) for row in cursor.fetchall()]


def staff(role, password=None):
    return StaffUser.objects.db_manager("deploy").create_user(
        f"vitals_test_{secrets.token_hex(8)}", role_code=role, password=password,
    )


def events(actor):
    return query(
        "SELECT EventType, Outcome, ObjectType, PatientId, ObjectId, Detail "
        "FROM audit.AuditEvent WHERE StaffUserId = %s ORDER BY AuditEventId",
        actor.pk,
    )


def make_encounter():
    return query(
        "INSERT clinical.Encounter (PatientId, ProviderStaffUserId, CheckedInByStaffUserId, ModifiedByStaffUserId) "
        "OUTPUT inserted.EncounterId VALUES (%s, %s, %s, %s)",
        patient_id, provider.pk, clerk.pk, clerk.pk,
    )[0][0]


def refused(actor, error, action, description):
    before = events(actor)
    try:
        action()
    except error:
        check(events(actor) == before, description)
    else:
        check(False, description)


clerk = staff(Role.FRONT_DESK)
medical_assistant = staff(Role.MEDICAL_ASSISTANT)
nurse = staff(Role.NURSE)
provider = staff(Role.PROVIDER)
patient_id = query(
    "INSERT clinical.Patient (FirstName, LastName, DateOfBirth, SexAtBirth, AddressLine1, City, "
    "StateCode, PostalCode, Phone, ModifiedByStaffUserId) OUTPUT inserted.PatientId "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
    "Synthetic", "Rooming Fixture", date(1990, 1, 2), "U", "1 Example Road", "Testville",
    "NY", "00000", "0000000000", clerk.pk,
)[0][0]
encounter_id = make_encounter()
other_encounter_id = make_encounter()
measurement = {
    "systolic_mmhg": 121, "diastolic_mmhg": 79, "pulse_bpm": 72, "temp_f": Decimal("98.6"),
    "weight_lb": Decimal("150.5"), "height_in": Decimal("65.5"), "spo2_pct": 99,
}
record_id = vitals.save_vitals(medical_assistant, encounter_id=encounter_id, **measurement)
check(events(medical_assistant) == [("Create", "Success", "Vitals", patient_id, record_id, None)],
      "MA create returns the same reading ID that the ledger records")
rows = vitals.list_vitals(provider, patient_id=patient_id)
check(len(rows) == 1 and rows[0]["VitalsId"] == record_id and rows[0]["EncounterId"] == encounter_id
      and rows[0]["TempF"] == Decimal("98.6")
      and events(provider) == [("View", "Success", "Vitals", patient_id, None, None)],
      "Provider reads the audited patient-wide row with the correct encounter and decimal value")
refused(provider, vitals.VitalsRoleDenied,
        lambda: vitals.save_vitals(provider, encounter_id=encounter_id, pulse_bpm=72),
        "refuses a Provider write before sending a clinical procedure call")
refused(clerk, vitals.VitalsRoleDenied, lambda: vitals.list_vitals(clerk, patient_id=patient_id),
        "refuses a Front Desk read")
refused(medical_assistant, vitals.VitalsInvalid,
        lambda: vitals.save_vitals(medical_assistant, encounter_id=encounter_id, pulse_bpm=0),
        "rejects an input outside the existing SQL limits without a write audit")
refused(nurse, vitals.VitalsNotFound,
        lambda: vitals.save_vitals(nurse, encounter_id=other_encounter_id,
                                   vitals_id=record_id, pulse_bpm=73, change_reason="Synthetic correction"),
        "rejects correcting a reading from a different encounter")
corrected = vitals.save_vitals(
    nurse, encounter_id=encounter_id, vitals_id=record_id, pulse_bpm=73, change_reason="Synthetic correction",
)
check(corrected == record_id
      and query("SELECT PulseBpm FROM history.Vitals WHERE VitalsId = %s", record_id) == [(72,)]
      and events(nurse) == [("Update", "Success", "Vitals", patient_id, record_id, None)],
      "Nurse corrects the same reading, creates temporal history, and audits the correction")
try:
    vitals.mark_vitals_error(nurse, encounter_id=other_encounter_id, vitals_id=record_id, reason="Synthetic retake")
except vitals.VitalsNotFound:
    check(events(nurse)[-2:] == [
        ("View", "Success", "Encounter", patient_id, other_encounter_id, None),
        ("View", "Success", "Vitals", patient_id, None, None),
    ], "audits both scope reads and refuses a mark-in-error from another encounter")
else:
    check(False, "refuses a mark-in-error from another encounter")

vitals.mark_vitals_error(nurse, encounter_id=encounter_id, vitals_id=record_id, reason="Synthetic duplicate measurement")
try:
    vitals.mark_vitals_error(
        nurse, encounter_id=encounter_id, vitals_id=record_id, reason="Synthetic duplicate measurement",
    )
except vitals.VitalsConflict:
    check(len([event for event in events(nurse) if event[0] == "Update"]) == 2,
          "refuses a repeat mark-in-error without an additional change audit")
else:
    check(False, "refuses a repeat mark-in-error")
marked = vitals.list_vitals(medical_assistant, patient_id=patient_id)
check(len(marked) == 1 and marked[0]["VitalsId"] == record_id and marked[0]["Status"] == "EnteredInError"
      and [event for event in events(nurse) if event[0] == "Update"][-1]
      == ("Update", "Success", "Vitals", patient_id, record_id, None),
      "mark-in-error preserves the original row and records the update")

# A stale role in memory can dispatch to a runtime alias, but the SQL actor check still refuses it.
provider.role_code = Role.NURSE
try:
    vitals.save_vitals(provider, encounter_id=encounter_id, pulse_bpm=72)
except vitals.VitalsDenied:
    check(events(provider)[-1] == ("AccessDenied", "Denied", "Vitals_Save", None, None, None),
          "SQL rechecks the persisted role and records a minimal denial")
else:
    check(False, "SQL rechecks the persisted role and records a minimal denial")


def post(client, url, **data):
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def sign_in(role):
    password = secrets.token_urlsafe(24)
    actor = staff(role, password)
    client = Client(enforce_csrf_checks=True, HTTP_HOST="localhost")
    login = reverse("account_login")
    enrollment = reverse("mfa_activate_totp")
    client.get(login)
    result = post(client, login, login=actor.username, password=password)
    check(result.status_code == 302 and result.url == enrollment, f"{role} rooming user must enroll MFA")
    client.get(enrollment)
    post(client, reverse("account_reauthenticate"), password=password)
    client.get(enrollment)
    code = format_hotp_value(hotp_value(client.session["mfa.totp.secret"], int(time.time()) // 30))
    check(post(client, enrollment, code=code).status_code == 302, f"{role} enrolls MFA")
    return actor, client


web_ma, ma_client = sign_in(Role.MEDICAL_ASSISTANT)
search = reverse("patients:search")
open_url = reverse("patients:open_rooming")
ma_client.get(search)
selection = post(ma_client, open_url, patient_id=patient_id)
check(selection.status_code == 302 and re.fullmatch(r"/patients/vitals/[-\w]{24}/", selection.url),
      "opens the workspace via an opaque session handle")
room = selection.url
initial = ma_client.get(room)
check(initial.status_code == 200 and b"<legend>Context</legend>" in initial.content
      and "no-store" in initial["Cache-Control"], "shows the Context row with pregnancy context on an uncached screen")
check(ma_client.post(room, {"action": "save"}).status_code == 403, "rejects missing CSRF")
details = {
    "encounter_id": encounter_id, "pregnancy_context": "pregnant",
    "systolic_mmhg": 160, "diastolic_mmhg": 89, "pulse_bpm": 121, "temp_f": "100.4",
    "spo2_pct": 94, "room_air_at_sea_level": "on",
}
assertions = ("Severe-range blood pressure in pregnancy", "Pulse outside", "maternal fever threshold",
              "Oxygen saturation below")
review = post(ma_client, room, action="save", **details)
receipt = re.search(rb'name="receipt" value="([a-z0-9]{32})"', review.content)
check(review.status_code == 200 and receipt and all(text.encode() in review.content for text in assertions)
      and not any(row[0] == "Create" for row in events(web_ma)), "flags the four maternal thresholds before writing")
receipt = receipt[1].decode()
check(Session.objects.get(session_key=receipt).get_decoded().keys() == {"registration_warning_digest", "_session_expiry"},
      "the confirmation receipt stores only its digest and expiry")
check(post(ma_client, room, action="confirm", receipt=receipt,
           **{**details, "pregnancy_context": "nonpregnant"}).status_code == 409
      and not any(row[0] == "Create" for row in events(web_ma)), "rejects a changed pregnancy context")
post_result = post(ma_client, room, action="confirm", receipt=receipt, **details)
check(post_result.status_code == 302 and post_result.url == room, "accepts the exact confirmed reading")
create_events = [row for row in events(web_ma) if row[0] == "Create"]
check(len(create_events) == 1 and create_events[0][:4] == ("Create", "Success", "Vitals", patient_id)
      and create_events[0][5] is None, "records the write once without pregnancy context in the ledger")
check(post(ma_client, room, action="confirm", receipt=receipt, **details).status_code == 409
      and [row for row in events(web_ma) if row[0] == "Create"] == create_events, "rejects confirmation replay")
check(post(ma_client, room, action="save", **{**details, "encounter_id": 2_147_483_647}).status_code == 400,
      "rejects an encounter outside the selected patient")
check(post(ma_client, room, action="mark_error", vitals_id=create_events[0][4], reason="Synthetic retake").status_code == 302
      and b"Entered in error" in ma_client.get(room).content, "marks a saved reading in error and keeps it in history")

# Respiratory rate, pain, position and a note (spec 08 §9.4). Pain 0 is a real score.
detail = {
    "encounter_id": encounter_id, "pregnancy_context": "nonpregnant", "pulse_bpm": 72,
    "resp_rate_per_min": 16, "pain_score": 0, "position": "Sitting", "vitals_note": "Synthetic left arm",
}
check(post(ma_client, room, action="save", **{**detail, "resp_rate_per_min": 61}).status_code == 400,
      "refuses a respiratory rate above 60")
check(post(ma_client, room, action="save", **{**detail, "position": "Kneeling"}).status_code == 400,
      "refuses an unknown position")
flagged = post(ma_client, room, action="save", **{**detail, "pregnancy_context": "pregnant", "pulse_bpm": 121})
check(flagged.status_code == 200 and b'<th scope="row">Position</th><td data-label="Today">Sitting</td>' in flagged.content
      and b"Synthetic left arm" in flagged.content, "reads back position and note before saving a flagged reading")
check(post(ma_client, room, action="save", **detail).status_code == 302, "saves respiratory rate, pain, position and note")
saved = query("""SELECT TOP (1) v.RespRatePerMin, v.PainScore, v.Position, v.VitalsNote FROM clinical.Vitals AS v
                 WHERE v.EncounterId = %s ORDER BY v.VitalsId DESC""", encounter_id)
check(saved == [(16, 0, "Sitting", "Synthetic left arm")], "stores the new vitals fields as entered")
history_page = ma_client.get(room).content
check(b"16 breaths/min" in history_page and b"pain 0/10" in history_page and b"sitting" in history_page
      and b"Synthetic left arm" in history_page, "shows the new fields in vitals history")

web_billing, billing_client = sign_in(Role.BILLING)
billing_client.get(search)
before = events(web_billing)
check(post(billing_client, open_url, patient_id=patient_id).status_code == 403
      and events(web_billing)[len(before):] == [("AccessDenied", "Denied", "RoomingVitals", None, None, None)],
      "denies Billing with one patient-free ledger event")

web_provider, provider_client = sign_in(Role.PROVIDER)
provider_client.get(search)
provider_room = post(provider_client, open_url, patient_id=patient_id).url
provider_page = provider_client.get(provider_room)
check(provider_client.get(room).status_code == 404
      and provider_page.status_code == 200 and b"Vitals history" in provider_page.content
      and b"<legend>Context</legend>" not in provider_page.content, "Provider sees audited history through their own handle")
before = events(web_provider)
check(post(provider_client, provider_room, action="save", **details).status_code == 403
      and events(web_provider)[len(before):] == [("AccessDenied", "Denied", "RoomingVitals", None, None, None)],
      "denies Provider writes before any patient reads")

# The chart reads the two role-specific projections over the same selected patient.
query(
    "UPDATE clinical.Encounter SET Status = 'Signed', SignedAt = SYSUTCDATETIME(), "
    "SignedByStaffUserId = %s OUTPUT inserted.EncounterId WHERE EncounterId = %s",
    provider.pk, other_encounter_id,
)
query(
    "INSERT clinical.EncounterNote (EncounterId, NoteText, Assessment, PlanText, ModifiedByStaffUserId) "
    "OUTPUT inserted.EncounterId VALUES (%s, %s, %s, %s, %s)",
    other_encounter_id, "Synthetic private visit note", "Synthetic assessment", "Synthetic plan", provider.pk,
)
search_results = post(provider_client, search, last_name_prefix="Rooming Fixture")
chart_open = reverse("patients:open_chart")
check(search_results.status_code == 200 and chart_open.encode() in search_results.content,
      "clinical search results open the chart from the patient name")
# This workspace already has a selection made through the vitals route.
provider_handle = provider_room.rstrip("/").rsplit("/", 1)[1]
chart_url = reverse("patients:chart_summary", args=[provider_handle])
before = events(web_provider)
started = time.monotonic()
summary = provider_client.get(chart_url)
elapsed = time.monotonic() - started
check(summary.status_code == 200 and b"Synthetic private visit note" in summary.content
      and b"Synthetic plan" in summary.content and provider_room.encode() in summary.content
      and "no-store" in summary["Cache-Control"],
      "Provider chart shows the signed note, linked vitals and a private response")
check(elapsed < 2, f"Provider chart response under two seconds ({elapsed:.3f} s)")
check(events(web_provider)[len(before):] == [
          ("View", "Success", "PatientSummary", patient_id, None, None),
          ("View", "Success", "ReconciliationFlag", patient_id, None, None),
      ],
      "Provider chart audits both the summary and open flag list")
before = events(web_ma)
ma_handle = room.rstrip("/").rsplit("/", 1)[1]
ma_summary = ma_client.get(reverse("patients:chart_summary", args=[ma_handle]))
check(ma_summary.status_code == 200 and b"Synthetic plan" in ma_summary.content
      and b"Synthetic private visit note" not in ma_summary.content
      and b"Synthetic assessment" not in ma_summary.content
      and events(web_ma)[len(before):] == [
          ("View", "Success", "RoomingView", patient_id, None, None),
          ("View", "Success", "ReconciliationFlag", patient_id, None, None),
      ],
      "MA chart uses the restricted projection and audits the view")

web_nurse, nurse_client = sign_in(Role.NURSE)
nurse_client.get(search)
nurse_selection = post(nurse_client, chart_open, patient_id=patient_id)
check(nurse_selection.status_code == 302 and re.fullmatch(r"/patients/chart/[-\w]{24}/", nurse_selection.url),
      "opens a chart with a session-scoped handle")
check(nurse_client.post(chart_open, {"patient_id": patient_id}).status_code == 403, "requires CSRF to select a chart")
before = events(web_nurse)
check(nurse_client.get(chart_url).status_code == 404 and events(web_nurse) == before,
      "a handle from another login does not disclose patient data")
nurse_chart = nurse_client.get(nurse_selection.url)
check(nurse_chart.status_code == 200 and b"Synthetic private visit note" in nurse_chart.content
      and events(web_nurse)[len(before):] == [
          ("View", "Success", "PatientSummary", patient_id, None, None),
          ("View", "Success", "ReconciliationFlag", patient_id, None, None),
      ],
      "Nurse can see the signed note through their own audited chart")
medications = nurse_client.get(nurse_selection.url + "medications/")
check(medications.status_code == 200 and b"<h2>Medications</h2>" in medications.content
      and b"Synthetic private visit note" not in medications.content,
      "medications tab displays the current list without the unrelated note")

before = events(web_billing)
check(billing_client.get(chart_url).status_code == 403
      and events(web_billing)[len(before):] == [("AccessDenied", "Denied", "PatientChart", None, None, None)],
      "Billing chart denial writes one patient-free event")


# --- US-12 and US-13 through the normal MFA-gated workspace routes -----------------------------
# Enke might ask whether an MA's flag updates the chart lists. The form writes
# its own ledger object and the nurse can resolve it independently.
def select_intake(client, room_url):
    selection = post(client, room_url, action="select_intake", encounter_id=encounter_id)
    check(selection.status_code == 302 and selection.url == room_url,
          "selects intake through a POST and redirects to the opaque rooming URL")
    return client.get(room_url)


def intake_values(client, room_url):
    response = select_intake(client, room_url)
    version = re.search(rb'name="row_version" value="([0-9T:.-]+)"', response.content)
    check(response.status_code == 200 and version is not None, "rooming form carries the exact intake token")
    return {"action": "save_intake", "encounter_id": encounter_id, "row_version": version[1].decode()}


submitted = {**intake_values(ma_client, room), "chief_complaint": "Synthetic intake complaint",
             "intake_notes": "Synthetic intake answers"}
before = events(web_ma)
saved = post(ma_client, room, **submitted)
check(saved.status_code == 302 and saved.url == room, "MA saves intake and returns to the opaque rooming URL")
stale = post(ma_client, room, **(submitted | {"intake_notes": "Synthetic stale edits"}))
check(stale.status_code == 409
      and all(text in stale.content for text in (b"Currently saved", b"Synthetic intake answers",
                                                b"Your draft", b"Synthetic stale edits", b"Save my changes"))
      and b"?encounter=" not in stale.content
      and [row for row in events(web_ma)[len(before):] if row[0] == "Update"] ==
      [("Update", "Success", "Encounter", patient_id, encounter_id, None)],
      "stale intake shows saved and typed values without another write or an encounter query parameter")
provider_intake = select_intake(provider_client, provider_room)
check(b"Synthetic intake complaint" in provider_intake.content and b"Synthetic intake answers" in provider_intake.content
      and b"Save intake" not in provider_intake.content, "Provider sees both saved intake fields in read-only rooming")
visit_list = reverse("patients:visits", args=[provider_handle])
visit = post(provider_client, visit_list, encounter_id=encounter_id)
check(visit.status_code == 302 and b"Synthetic intake complaint" in provider_client.get(visit.url).content,
      "Provider sees the chief complaint on the normal visit detail page")
before = events(web_provider)
check(post(provider_client, provider_room, **submitted).status_code == 403 and events(web_provider)[len(before):] ==
      [("AccessDenied", "Denied", "Encounter", None, None, None)], "Provider intake POST is refused and audited")
nurse_handle = nurse_selection.url.rstrip("/").rsplit("/", 1)[1]
nurse_room = reverse("patients:rooming", args=[nurse_handle])
check(post(nurse_client, nurse_room, **(submitted | intake_values(nurse_client, nurse_room) |
                                       {"intake_notes": "Synthetic nurse clarification"})).status_code == 302,
      "Nurse updates intake with the current token")

medication_id = query(
    "INSERT clinical.Medication (PatientId, DrugName, DoseAmount, DoseUnit, Route, Frequency, ModifiedByStaffUserId) "
    "OUTPUT inserted.MedicationId VALUES (%s, N'Synthetic linked drug', 5, 'mg', 'Oral', N'Daily', %s)",
    patient_id, provider.pk,
)[0][0]
raise_url = reverse("patients:rooming_raise_flag", args=[ma_handle])
flag_data = {"flag_type": "Medication", "item": f"Medication:{medication_id}",
             "note": "Synthetic discrepancy", "encounter_id": encounter_id}
flag_form = ma_client.get(raise_url)
check(flag_form.status_code == 200 and b"Synthetic linked drug 5 mg Oral, Daily" in flag_form.content,
      "flag form identifies the current medication by name and dose")
check(ma_client.post(raise_url, flag_data).status_code == 403,
      "flag form requires CSRF before creating a flag")
before = events(web_ma)
check(post(ma_client, raise_url, **flag_data).status_code == 302, "MA sends a flag linked to the encounter and medication")
created = [row for row in events(web_ma)[len(before):] if row[0] == "Create"]
check(len(created) == 1 and created[0][:4] == ("Create", "Success", "ReconciliationFlag", patient_id)
      and created[0][5] is None, "flag creation audits the generated ID without free text")
flag_id = created[0][4]
ma_page = ma_client.get(room)
nurse_page = nurse_client.get(nurse_selection.url)
check(b"Synthetic discrepancy" in ma_page.content and b"Resolve flag" not in ma_page.content
      and b"Synthetic discrepancy" in nurse_page.content and b"Resolve flag" in nurse_page.content,
      "open flag appears in rooming and chart with role-appropriate actions")
resolution = {"flag_id": flag_id, "resolution_note": "Synthetic resolution"}
before = events(web_ma)
check(post(ma_client, reverse("patients:rooming_resolve_flag", args=[ma_handle]), **resolution).status_code == 403
      and events(web_ma)[len(before):] == [("AccessDenied", "Denied", "ReconciliationFlag", None, None, None)],
      "MA resolution POST is refused and audited")
check(post(nurse_client, reverse("patients:resolve_flag", args=[nurse_handle]), **resolution).status_code == 302
      and b"Synthetic discrepancy" not in nurse_client.get(nurse_selection.url).content
      and b"Synthetic discrepancy" not in ma_client.get(room).content, "resolved flag leaves both open panels")
