"""Verify US-14/15/18 via MFA, CSRF, runtime aliases and committed ledger rows."""

import re
import time
from datetime import timedelta

from django.utils import timezone

from clinical_fixtures import Role, check, encounter, events, finish, open_list, patient, post, query, sign_in, staff

clerk = staff(Role.FRONT_DESK)
nurse, nurse_client = sign_in(Role.NURSE)
provider, provider_client = sign_in(Role.PROVIDER)
ma, ma_client = sign_in(Role.MEDICAL_ASSISTANT)
patient_id = patient(clerk)
other_id = patient(clerk)
other_encounter = encounter(other_id, provider, clerk)

medications = open_list(nurse_client, patient_id, "medications")
page = nurse_client.get(medications)
check(page.status_code == 200 and "no-store" in page["Cache-Control"], "Nurse opens the private medication list")
check(nurse_client.post(medications, {"action": "save"}).status_code == 403, "clinical list POST requires CSRF")
medication = {
    "drug_name": "Synthetic dose example", "dose_amount": "5", "dose_unit": "mg",
    "route": "Oral", "frequency": "Daily", "change_reason": "Synthetic initial entry",
}
check(post(nurse_client, medications, action="save", **medication).status_code == 302, "Nurse adds medication")
medication_id, row_version = query(
    "SELECT MedicationId, RowVer FROM clinical.Medication WHERE PatientId = %s", patient_id,
)[0]
check(("Create", "Success", "Medication", patient_id, medication_id, None) in events(nurse),
      "medication create audit links the patient and saved ID")
edit = post(nurse_client, medications, action="edit", record_id=medication_id)
check(edit.status_code == 200 and row_version.hex().encode() in edit.content, "change form carries the read version")
new_dose = {**medication, "dose_amount": "10", "change_reason": "Synthetic dose adjustment"}
change = {
    **new_dose, "record_id": medication_id, "row_version": row_version.hex(), "status": "Active",
}
provider_meds = open_list(provider_client, patient_id, "medications")
check(post(provider_client, provider_meds, action="save", **change).status_code == 302, "Provider changes the dose")
check(post(nurse_client, medications, action="save", **change).status_code == 409, "stale medication change returns conflict")
check(("Update", "Success", "Medication", patient_id, medication_id, None) in events(provider)
      and not any(row[0] == "Update" for row in events(nurse)), "only the accepted dose change has an update audit")
ma_meds = open_list(ma_client, patient_id, "medications")
history = post(ma_client, ma_meds, action="history", record_id=medication_id)
check(history.status_code == 200 and all(value in history.content for value in (
    b"Synthetic initial entry", b"Synthetic dose adjustment", b"Synthetic Nurse", b"Synthetic Provider", b"(UTC)",
)), "MA can read both temporal doses with their reasons, actors and times")
check(("View", "Success", "MedicationHistory", patient_id, medication_id, None) in events(ma),
      "dose history read is audited")
before = events(ma)
check(post(ma_client, ma_meds, action="save", **medication).status_code == 403
      and events(ma)[len(before):] == [("AccessDenied", "Denied", "Medication", None, None, None)],
      "denies and audits an MA medication write before reading patient data")
check(post(nurse_client, medications, action="review", encounter_id=other_encounter).status_code == 404
      and events(nurse)[-1] == ("AccessDenied", "Denied", "Medication", None, None, None),
      "denies and audits reconciliation against another patient's encounter")
check(post(nurse_client, medications, action="review").status_code == 302
      and ("Create", "Success", "MedicationReview") in [event[:3] for event in events(nurse)]
      and b"Last reviewed with the patient" in nurse_client.get(medications).content,
      "reconciliation creates and reads back an audited review stamp")

other_meds = open_list(provider_client, other_id, "medications")
before = events(provider)
check(post(provider_client, other_meds, action="history", record_id=medication_id).status_code == 404
      and events(provider)[len(before):] == [
          ("View", "Success", "Medication", other_id, None, None),
          ("AccessDenied", "Denied", "Medication", None, None, None),
      ], "cross-patient history stops before the history procedure and records a minimal denial")

def check_wrong_patient(client, actor, url, object_type, data):
    for action in ("save", "edit", "confirm"):
        before = events(actor)
        response = post(client, url, action=action, **data)
        check(response.status_code == 404
              and events(actor)[len(before):] == [
                  ("View", "Success", object_type, other_id, None, None),
                  ("AccessDenied", "Denied", object_type, None, None, None),
              ], f"{action} refuses a {object_type} ID from another patient's chart")


check_wrong_patient(provider_client, provider, other_meds, "Medication", change)
readback = nurse_client.get(medications)
check(b"Synthetic dose adjustment" in readback.content and b"Synthetic Provider" in readback.content,
      "medication list shows the latest reason and actor")
future = (timezone.localdate() + timedelta(days=7)).isoformat()
discontinue = {**change, "start_date": future, "status": "Discontinued"}
discontinue_response = post(nurse_client, medications, action="save", **discontinue)
check(discontinue_response.status_code == 400 and b"earlier date" in discontinue_response.content
      and future.encode() in discontinue_response.content,
      "future medication start displays a field error on discontinue")

allergies = open_list(nurse_client, patient_id, "allergies")
allergy = {"allergen": "Synthetic allergen", "allergen_type": "Other", "reaction": "Synthetic reaction", "severity": "Severe"}
check(post(nurse_client, allergies, action="save", **{**allergy, "reaction": ""}).status_code == 400,
      "allergy reaction is required")
check(post(nurse_client, allergies, action="save", **{**allergy, "severity": "Unknown"}).status_code == 400,
      "allergy severity must be one of the approved choices")
check(post(nurse_client, allergies, action="save", **allergy).status_code == 302, "Nurse adds allergy")
allergy_id, allergy_version = query(
    "SELECT AllergyId, RowVer FROM clinical.Allergy WHERE PatientId = %s", patient_id,
)[0]
duplicate = post(nurse_client, allergies, action="save", **allergy)
check(duplicate.status_code == 409 and b"That allergy is already on the active list" in duplicate.content
      and b"Synthetic reaction" in duplicate.content,
      "duplicate allergy returns a conflict and keeps the entered values")
check(post(nurse_client, allergies, action="save", onset_date=future, **allergy).status_code == 400,
      "allergy onset cannot be in the future")
allergy_edit = {
    **allergy, "record_id": allergy_id, "row_version": allergy_version.hex(),
    "status": "Active", "change_reason": "Synthetic allergy clarification",
}
check(post(nurse_client, allergies, action="save", **allergy_edit).status_code == 302,
      "Nurse updates the allergy with a reason")
check(post(nurse_client, allergies, action="save", **allergy_edit).status_code == 409,
      "stale allergy edit is refused")
check(b"Synthetic allergy clarification" in nurse_client.get(allergies).content,
      "allergy list displays the last change reason")
other_allergies = open_list(provider_client, other_id, "allergies")
check_wrong_patient(provider_client, provider, other_allergies, "Allergy", allergy_edit)
allergy_version, = query("SELECT RowVer FROM clinical.Allergy WHERE AllergyId = %s", allergy_id)[0]
wrong = {
    **allergy, "record_id": allergy_id, "row_version": allergy_version.hex(),
    "status": "EnteredInError", "change_reason": "Synthetic duplicate entry",
}
before = events(nurse).count(("Update", "Success", "Allergy", patient_id, allergy_id, None))
review = post(nurse_client, allergies, action="save", **wrong)
receipt = re.search(rb'name="receipt" value="([a-z0-9]{32})"', review.content)
check(review.status_code == 200 and receipt is not None
      and events(nurse).count(("Update", "Success", "Allergy", patient_id, allergy_id, None)) == before == 1,
      "marking an allergy in error requires review before writing")
if receipt is not None:
    token = receipt[1].decode()
    check(post(nurse_client, allergies, action="confirm", receipt=token,
               **{**wrong, "change_reason": "Changed reason"}).status_code == 409,
          "confirmation refuses a changed reason")
    check(post(nurse_client, allergies, action="confirm", receipt=token, **wrong).status_code == 302,
          "confirmation updates the exact allergy version")
    before = events(nurse).count(("Update", "Success", "Allergy", patient_id, allergy_id, None))
    check(post(nurse_client, allergies, action="confirm", receipt=token, **wrong).status_code == 409
          and events(nurse).count(("Update", "Success", "Allergy", patient_id, allergy_id, None)) == before == 2,
          "confirmation receipt is single-use and the allergy update is audited once")
    before = events(nurse)
    check(post(nurse_client, allergies, action="edit", record_id=allergy_id).status_code == 409
          and events(nurse)[len(before):] == [("View", "Success", "Allergy", patient_id, None, None)],
          "editing an entered-in-error record is a conflict without an access denial")
# The review stamp keeps whole seconds; a change within a second of it counts as after the review.
time.sleep(1.2)
check(post(nurse_client, allergies, action="review").status_code == 302
      and ("Create", "Success", "AllergyReview") in [event[:3] for event in events(nurse)]
      and b"Last reviewed with the patient" in nurse_client.get(allergies).content,
      "allergy reconciliation has its own stamp and audit")
summary = allergies.rstrip("/").rsplit("/", 1)[0] + "/"
check(b"No known allergies" in nurse_client.get(summary).content
      and b"No known allergies" in nurse_client.get(allergies).content,
      "a review after the last allergy change confirms no known allergies")

# An allergy added and made inactive after that review: the review confirmed a different list.
time.sleep(1.2)
second = {**allergy, "allergen": "Synthetic second allergen"}
check(post(nurse_client, allergies, action="save", **second).status_code == 302, "Nurse adds a second allergy")
second_id, second_version = query(
    "SELECT AllergyId, RowVer FROM clinical.Allergy WHERE PatientId = %s AND Status = 'Active'", patient_id,
)[0]
check(post(nurse_client, allergies, action="save", **{
    **second, "record_id": second_id, "row_version": second_version.hex(),
    "status": "Inactive", "change_reason": "Synthetic resolved allergy",
}).status_code == 302, "Nurse makes the second allergy inactive")
for url, where in ((summary, "summary"), (allergies, "Allergies tab")):
    page = nurse_client.get(url).content
    check(b"No active allergies, not confirmed" in page or b"the list changed after the last review" in page,
          f"{where}: an allergy change after the review is not shown as confirmed")
    check(b"No known allergies</span>" not in page, f"{where}: no 'No known allergies' badge after the change")
ma_allergies = open_list(ma_client, patient_id, "allergies")
ma_page = ma_client.get(ma_allergies).content
check(b"Allergies not recorded" not in ma_page and b"No active allergies, not confirmed" in ma_page,
      "MA Allergies tab: the banner and the page show the same allergy state")
finish()
