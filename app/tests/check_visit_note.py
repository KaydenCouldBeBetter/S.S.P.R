"""Verify US-17 over real MFA and CSRF with disposable synthetic visits."""

import re
import sys
from datetime import timedelta

from clinical_fixtures import Role, check, encounter, events, finish, patient, post, query, sign_in, staff
from django.contrib.sessions.models import Session
from django.urls import resolve, reverse
from django.utils import timezone
from patients.registration_confirmation import issue_confirmation


def visits(client, patient_id):
    client.get(reverse("patients:search"))
    response = post(client, reverse("patients:open_chart"), patient_id=patient_id)
    if response.status_code != 302:
        sys.exit("FAIL open a patient chart")
    handle = resolve(response.url).kwargs["handle"]
    return reverse("patients:visits", args=[handle])


def open_note(client, index, encounter_id):
    response = post(client, index, encounter_id=encounter_id)
    if response.status_code != 302:
        sys.exit("FAIL open a selected encounter")
    return response.url


def child(url, name):
    return reverse(f"patients:visit_{name}", kwargs=resolve(url).kwargs)


def version(encounter_id):
    return query("SELECT RowVer FROM clinical.EncounterNote WHERE EncounterId = %s", encounter_id)[0][0].hex()


def receipt(response):
    match = re.search(rb'name="receipt" value="([a-z0-9]{32})"', response.content)
    if response.status_code != 200 or not match:
        sys.exit("FAIL confirmation page contains a receipt")
    return match[1].decode()


def has_receipt_lifetime(token, minutes):
    remaining = Session.objects.get(session_key=token).expire_date - timezone.now()
    return timedelta(minutes=minutes - 1) < remaining <= timedelta(minutes=minutes)


def error(response, status, content):
    return response.status_code == status and content in response.content and "no-store" in response["Cache-Control"]


def denied(actor, before, operation, patient_id=None, encounter_id=None):
    return events(actor)[len(before):] == [("AccessDenied", "Denied", operation, patient_id, encounter_id, None)]


owner, owner_client = sign_in(Role.PROVIDER)
cover, cover_client = sign_in(Role.PROVIDER)
other_cover, other_cover_client = sign_in(Role.PROVIDER)
nurse, nurse_client = sign_in(Role.NURSE)
ma, ma_client = sign_in(Role.MEDICAL_ASSISTANT)
billing, billing_client = sign_in(Role.BILLING)
clerk = staff(Role.FRONT_DESK)
patient_id = patient(clerk)
encounter_id = encounter(patient_id, owner, clerk)
other_encounter = encounter(patient(clerk), owner, clerk)
second_visit = encounter(patient_id, owner, clerk)
owner_index = visits(owner_client, patient_id)
cover_index = visits(cover_client, patient_id)
check(owner_client.get(owner_index).status_code == 200, "Provider lists visits through the chart")
before = events(owner)
check(post(owner_client, owner_index, encounter_id=other_encounter).status_code == 404
      and events(owner)[len(before):] == [
          ("View", "Success", "EncounterList", patient_id, None, None),
          ("AccessDenied", "Denied", "VisitNote", None, None, None),
      ], "encounter from another patient is refused and audited before reading its note")
owner_url = open_note(owner_client, owner_index, encounter_id)
cover_url = open_note(cover_client, cover_index, encounter_id)
second_url = open_note(owner_client, owner_index, second_visit)
check(owner_client.get(second_url).status_code == 200 and owner_client.get(owner_url).status_code == 200,
      "two visits for the same chart remain open in one login")
before = events(owner)
missing_url = reverse("patients:visit_note", kwargs={**resolve(owner_url).kwargs, "visit": "expired"})
check(error(owner_client.get(missing_url), 404, b"Reload this visit") and events(owner) == before,
      "missing visit token supplies a private reload message without an AccessDenied event")
check(re.fullmatch(r"/patients/chart/[-\w]{24}/visits/[-\w]{24}/", owner_url), "visit URL contains only opaque identifiers")
before = events(cover)
check(cover_client.get(owner_url).status_code == 404 and denied(cover, before, "VisitNote"),
      "visit handle from another session is refused and audited")
check(owner_client.post(owner_url, {"action": "save_draft"}).status_code == 403, "draft POST requires CSRF")
draft = {"note": "Synthetic private note", "assessment": "Synthetic assessment", "plan": "Synthetic plan"}
initial = owner_client.get(owner_url)
check(initial.status_code == 200 and b"Save draft" in initial.content and "no-store" in initial["Cache-Control"],
      "assigned Provider sees the uncached draft editor")
check(post(owner_client, owner_url, action="save_draft", **draft).status_code == 302
      and ("Create", "Success", "EncounterNote", patient_id, encounter_id, None) in events(owner),
      "assigned Provider saves and audits the new draft")
first_version = version(encounter_id)
nurse_url = open_note(nurse_client, visits(nurse_client, patient_id), encounter_id)
nurse_draft = nurse_client.get(nurse_url)
check(nurse_draft.status_code == 200 and b"Synthetic private note" in nurse_draft.content
      and b"Save draft" not in nurse_draft.content and b"Find diagnosis" not in nurse_draft.content,
      "Nurse can read an unsigned draft without write controls")
early_text = "Synthetic addendum on an unsigned visit"
early_token = issue_confirmation(owner.pk, owner_client.session.session_key, {
    "action": "visit_addendum", "patient_id": patient_id, "encounter_id": encounter_id,
})
early = post(owner_client, owner_url, action="add_addendum", text=early_text, receipt=early_token)
check(error(early, 409, b"The visit changed or this action is no longer available.")
      and early_text.encode() in early.content
      and not Session.objects.filter(session_key=early_token).exists()
      and query("SELECT COUNT(*) FROM clinical.EncounterAddendum WHERE EncounterId = %s", encounter_id) == [(0,)],
      "SQL rejects an unsigned addendum after its valid receipt is consumed and no addendum is stored")
readonly = cover_client.get(cover_url)
check(readonly.status_code == 200 and b"Synthetic private note" in readonly.content
      and b"Take over this visit" in readonly.content and b"Save draft" not in readonly.content
      and b"Find diagnosis" not in readonly.content,
      "covering Provider sees the saved draft and takeover action before assignment")

before = events(cover)
check(post(cover_client, cover_url, action="save_draft", row_version=first_version, **draft).status_code == 403
      and denied(cover, before, "Note_Save", patient_id, encounter_id),
      "SQL denies and audits an unassigned Provider's draft write")
before = events(cover)
check(post(cover_client, cover_url, action="save_diagnosis", diagnosis_code="I10", sequence=1).status_code == 403
      and events(cover)[len(before):] == [
          ("View", "Success", "Encounter", patient_id, encounter_id, None),
          ("AccessDenied", "Denied", "EncounterDiagnosis_Save", patient_id, encounter_id, None),
      ], "signed-state read and SQL denial are both audited for an unassigned Provider's draft diagnosis write")
lookup = post(owner_client, owner_url, action="lookup", term="I10")
check(lookup.status_code == 200 and b'Essential (primary) hypertension' in lookup.content
      and lookup.request["QUERY_STRING"] == ""
      and ("Search", "Success", "DiagnosisCode", None, None, None) in events(owner),
      "assigned Provider looks up diagnoses in an audited POST without logging the term")
check(post(owner_client, owner_url, action="save_diagnosis", diagnosis_code="I10", sequence=1).status_code == 302
      and ("Create", "Success", "EncounterDiagnosis", patient_id, encounter_id, None) in events(owner),
      "assigned Provider saves a diagnosis")
invalid_note = post(owner_client, owner_url, action="save_draft", row_version="invalid",
                    **{**draft, "note": "Synthetic unsaved input"})
check(error(invalid_note, 400, b"Synthetic unsaved input"), "invalid draft keeps typed note and stays private")
diagnosis_conflict = post(owner_client, owner_url, action="save_diagnosis", diagnosis_code="E11.9", sequence=1,
                          reason="Synthetic occupied position")
check(error(diagnosis_conflict, 409, b"Synthetic occupied position") and b"E11.9" in diagnosis_conflict.content,
      "diagnosis conflict retains the bound change form")
owner_review = child(owner_url, "review")
owner_receipt = receipt(owner_client.get(owner_review))

takeover_url = child(cover_url, "takeover")
check(b"Take over this visit?" in cover_client.get(takeover_url).content, "takeover has its own review page")
other_cover_url = open_note(other_cover_client, visits(other_cover_client, patient_id), encounter_id)
other_takeover_url = child(other_cover_url, "takeover")
takeover_page = other_cover_client.get(other_takeover_url)
check(re.search(rb'name="expected_provider" value="' + str(owner.pk).encode() + rb'"', takeover_page.content),
      "takeover form carries the provider displayed during review")
check(post(cover_client, takeover_url, reason="Too short", expected_provider=owner.pk).status_code == 400,
      "takeover rejects a short reason")
reason = "Synthetic clinician coverage"
check(post(cover_client, takeover_url, reason=reason, expected_provider=owner.pk).status_code == 302
      and ("EncounterTakeover", "Success", "Encounter", patient_id, encounter_id, None) in events(cover)
      and query("SELECT ProviderStaffUserId, ChangeReason FROM clinical.Encounter WHERE EncounterId = %s",
                encounter_id) == [(cover.pk, reason)],
      "takeover commits the new owner and reason with the existing ledger event")
before = events(other_cover)
stale_takeover = post(other_cover_client, other_takeover_url, reason=reason, expected_provider=owner.pk)
check(error(stale_takeover, 409, b"The record changed")
      and events(other_cover) == before
      and query("SELECT ProviderStaffUserId FROM clinical.Encounter WHERE EncounterId = %s", encounter_id) == [(cover.pk,)],
      "a stale takeover cannot replace the new assignee or write an audit success")
before = events(owner)
check(post(owner_client, owner_url, action="save_draft", row_version=first_version, **draft).status_code == 403
      and denied(owner, before, "Note_Save", patient_id, encounter_id),
      "SQL denies and audits the previous assignee's draft write")
before = events(owner)
check(post(owner_client, owner_review, receipt=owner_receipt, row_version=first_version).status_code == 403
      and denied(owner, before, "Encounter_Sign", patient_id, encounter_id),
      "SQL denies a former assignee even with a valid pre-takeover confirmation")

updated = {**draft, "note": "Synthetic covering note"}
review_url = child(cover_url, "review")
result = post(cover_client, cover_url, action="save_review", row_version=first_version, **updated)
check(result.status_code == 302 and result.url == review_url
      and ("Update", "Success", "EncounterNote", patient_id, encounter_id, None) in events(cover),
      "new owner saves a draft and is sent to a separate sign review")
stale_draft = post(cover_client, cover_url, action="save_draft", row_version=first_version,
                   **{**draft, "note": "Synthetic unsaved stale draft"})
check(error(stale_draft, 409, b"Synthetic unsaved stale draft"), "stale draft conflict retains typed note")
reviewed_version = version(encounter_id)
review = cover_client.get(review_url)
old_receipt = receipt(review)
check(has_receipt_lifetime(old_receipt, 5), "sign review receipt keeps its five-minute lifetime")
check(b"Synthetic covering note" in review.content and b"Synthetic plan" in review.content
      and b"I10" in review.content and reviewed_version.encode() in review.content,
      "review shows the saved draft, active diagnoses and the exact note version")
check(post(cover_client, review_url, receipt=old_receipt, row_version=first_version).status_code == 409,
      "confirmation rejects an altered note version")
final_draft = {**updated, "note": "Synthetic final signed draft"}
check(post(cover_client, cover_url, action="save_draft", row_version=reviewed_version, **final_draft).status_code == 302,
      "new owner saves a later note version before signing")
check(post(cover_client, review_url, receipt=old_receipt, row_version=reviewed_version).status_code == 409,
      "SQL rejects signing stale reviewed text")
signed_version = version(encounter_id)
expired_token = receipt(cover_client.get(review_url))
Session.objects.filter(session_key=expired_token).update(expire_date=timezone.now() - timedelta(seconds=1))
expired = post(cover_client, review_url, receipt=expired_token, row_version=signed_version)
check(error(expired, 409, b"This review expired; reload to review again"),
      "expired sign review has a distinct private conflict message")
token = receipt(cover_client.get(review_url))
check(post(cover_client, review_url, receipt=token, row_version=signed_version).status_code == 302
      and ("Update", "Success", "EncounterSignature", patient_id, encounter_id, None) in events(cover),
      "covering Provider signs the reviewed version and audits the signature")
check(post(cover_client, review_url, receipt=token, row_version=signed_version).status_code == 409,
      "sign confirmation cannot be used again")
check(post(cover_client, cover_url, action="save_draft", row_version=signed_version, **draft).status_code == 409
      and query("SELECT NoteText FROM clinical.EncounterNote WHERE EncounterId = %s",
                encounter_id) == [(final_draft["note"],)],
      "signed draft rejects edits and preserves the original signed text")
check(post(owner_client, child(owner_url, "takeover"), reason=reason, expected_provider=cover.pk).status_code == 409,
      "a signed encounter cannot be taken over")

correction_url = child(owner_url, "correction")
correction = {"diagnosis_code": "I10", "reason": "Synthetic diagnosis correction"}
before = events(owner)
response = post(owner_client, correction_url, action="review", **correction)
mark_token = receipt(response)
check(not any(event[0] == "Update" for event in events(owner)[len(before):]),
      "diagnosis correction review creates no mutation")
check(post(owner_client, correction_url, action="confirm", receipt=mark_token,
           **{**correction, "reason": "Different synthetic reason"}).status_code == 409,
      "correction confirmation refuses an altered reason")
check(post(owner_client, correction_url, action="confirm", receipt=mark_token, **correction).status_code == 302
      and ("Update", "Success", "EncounterDiagnosis", patient_id, encounter_id, None) in events(owner),
      "a different Provider can mark a signed encounter diagnosis in error")
check(post(owner_client, correction_url, action="confirm", receipt=mark_token, **correction).status_code == 409,
      "correction receipt is single-use")
signed_lookup = post(owner_client, owner_url, action="lookup", term="E11.9")
check(signed_lookup.status_code == 200 and b'name="reason" maxlength="200" required' in signed_lookup.content,
      "signed diagnosis add form requires a reason")
before = events(owner)
missing_reason = post(owner_client, owner_url, action="save_diagnosis", diagnosis_code="E11.9", sequence=1)
check(error(missing_reason, 400, b"Enter a reason for changing a signed visit diagnosis.")
      and b'E11.9' in missing_reason.content
      and not any(event[0] == "Create" for event in events(owner)[len(before):]),
      "signed diagnosis add without a reason retains the form and writes no diagnosis")
diagnosis_reason = "Synthetic missing code correction"
check(post(owner_client, owner_url, action="save_diagnosis", diagnosis_code="E11.9", sequence=1,
           reason=diagnosis_reason).status_code == 302
      and ("Create", "Success", "EncounterDiagnosis", patient_id, encounter_id, None) in events(owner),
      "a different Provider can add a signed diagnosis with a reason omitted from audit detail")
check(error(post(owner_client, owner_url, action="save_diagnosis", diagnosis_code="E11.9", sequence=2,
                 reason="   "), 400, b"Enter a reason for changing a signed visit diagnosis."),
      "signed diagnosis move rejects a blank reason")
check(post(owner_client, owner_url, action="save_diagnosis", diagnosis_code="E11.9", sequence=2,
           reason=diagnosis_reason).status_code == 302
      and query("SELECT [Sequence], ChangeReason FROM clinical.EncounterDiagnosis "
                "WHERE EncounterId = %s AND DiagnosisCode = %s", encounter_id, "E11.9") == [(2, diagnosis_reason)],
      "signed diagnosis move records the new position and reason")
token = receipt(owner_client.get(owner_url))
check(has_receipt_lifetime(token, 30), "addendum receipt has a 30-minute lifetime")
addendum = {"action": "add_addendum", "text": "Synthetic dated addendum", "receipt": token}
check(post(owner_client, owner_url, **addendum).status_code == 302,
      "a different Provider can append an addendum after signature")
repeat = post(owner_client, owner_url, **addendum)
check(error(repeat, 409, b"This addendum may already have been added. Check the Addenda list before entering it again.")
      and b"Synthetic dated addendum" in repeat.content
      and query("SELECT COUNT(*) FROM clinical.EncounterAddendum WHERE EncounterId = %s", encounter_id) == [(1,)],
      "double-submitted addendum preserves input and commits exactly one append")
addendum_id, = query("SELECT AddendumId FROM clinical.EncounterAddendum WHERE EncounterId = %s", encounter_id)[0]
token = receipt(owner_client.get(owner_url))
long_addendum = "Synthetic length test " + "x" * (4000 - len("Synthetic length test "))
too_long = post(owner_client, owner_url, action="add_addendum", receipt=token, text=long_addendum + "x")
check(error(too_long, 400, (long_addendum + "x").encode()),
      "4,001-character addendum retains its text and returns an uncached validation error")
check(post(owner_client, owner_url, action="add_addendum", receipt=token, text=long_addendum).status_code == 302
      and query("SELECT MAX(LEN(AddendumText)) FROM clinical.EncounterAddendum WHERE EncounterId = %s",
                encounter_id) == [(4000,)],
      "4,000-character addendum is accepted with the same unused receipt")
signed_page = owner_client.get(owner_url)
check(signed_page.status_code == 200 and all(text in signed_page.content for text in (
    b"Locked", b"Synthetic dated addendum", b"Synthetic Provider", b"UTC", b"Synthetic diagnosis correction",
)) and b"Save draft" not in signed_page.content
      and ("Create", "Success", "EncounterAddendum", patient_id, addendum_id, None) in events(owner),
      "signed visit displays dated attributed addenda and correction history with an audited addendum ID")

nurse_url = open_note(nurse_client, visits(nurse_client, patient_id), encounter_id)
before = events(nurse)
nurse_page = nurse_client.get(nurse_url)
check(nurse_page.status_code == 200 and b"Synthetic final signed draft" in nurse_page.content
      and b"Add addendum" not in nurse_page.content
      and ("View", "Success", "EncounterNote", patient_id, encounter_id, None) in events(nurse)[len(before):],
      "Nurse can read the audited signed note without write controls")
before = events(nurse)
check(post(nurse_client, nurse_url, action="add_addendum", text="Synthetic refusal").status_code == 403
      and denied(nurse, before, "VisitNote"),
      "Nurse write is denied and audited before reaching the clinical procedures")
ma_index = visits(ma_client, patient_id)
before = events(ma)
check(ma_client.get(ma_index).status_code == 403 and denied(ma, before, "VisitNote"),
      "MA visit-note access is denied and audited")
before = events(billing)
check(billing_client.get(owner_url).status_code == 403 and denied(billing, before, "VisitNote"),
      "Billing visit-note access is denied and audited")
for role in (Role.FRONT_DESK, Role.PRACTICE_MANAGER, Role.SYSTEM_ADMIN):
    actor, client = sign_in(role)
    for url in (owner_index, owner_url, owner_review):
        before = events(actor)
        check(error(client.get(url), 403, b"You do not have access") and denied(actor, before, "VisitNote"),
              f"{role.label} is denied and ledgered on {resolve(url).url_name}")
finish()
