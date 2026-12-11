"""Exercise the Front Desk correction pages with real MFA and CSRF."""

import os
import secrets
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")
if os.environ.get("DB_NAME") not in {"db_lab2_test"}:
    sys.exit("Front Desk correction checks require a disposable lab database.")

import django

django.setup()

from django.urls import reverse

from accounts.models import Role
from front_desk_fixtures import browser_post, check, events, patient, query, sign_in
from patients import front_desk as desk

search = reverse("patients:search")
open_workspace = reverse("patients:open_front_desk")
clerk, client = sign_in(Role.FRONT_DESK, search)
name = f"Synthetic{secrets.token_hex(8)}"
patient_id = patient(clerk, last_name=name)
other_id = patient(clerk)

client.get(search)
check(browser_post(client, search, last_name_prefix=name).status_code == 200, "searches for the fixture")
check(client.post(open_workspace, {"patient_id": patient_id}).status_code == 403, "requires CSRF to select a patient")
opened = browser_post(client, open_workspace, patient_id=patient_id)
check(opened.status_code == 302 and str(patient_id) not in opened.url.split("/"),
      "selects the patient with an opaque handle")
workspace = opened.url
identity = f"{workspace}correct-identity/"
cancel = f"{workspace}cancel-check-in/"

page = client.get(identity)
check(page.status_code == 200 and "no-store" in page["Cache-Control"]
      and b"Current date of birth" in page.content, "renders the private correction page")
row_version = bytes(query("SELECT RowVer FROM clinical.Patient WHERE PatientId = %s", patient_id)[0][0]).hex()
correction = {"row_version": row_version, "date_of_birth": "1991-02-03", "change_reason": "PhotoId"}
check(client.post(identity, correction).status_code == 403, "requires CSRF to correct identity")
invalid = browser_post(client, identity, **(correction | {"change_reason": name}))
check(invalid.status_code == 400 and invalid["Content-Type"].startswith("text/plain") and name.encode() not in invalid.content,
      "rejects free text with a patient-free response")
saved = browser_post(client, identity, **correction)
check(saved.status_code == 302 and saved.url == workspace
      and b"Patient identity corrected." in client.get(workspace).content, "saves identity and confirms on the workspace")
stale = browser_post(client, identity, **correction)
check(stale.status_code == 409 and stale["Content-Type"].startswith("text/plain") and name.encode() not in stale.content
      and query("SELECT DateOfBirth, SexAtBirth FROM clinical.Patient WHERE PatientId = %s", patient_id)
      == [(date(1991, 2, 3), "U")], "rejects a replay and preserves the unedited field")

provider = desk.list_providers(clerk)[0]["StaffUserId"]
check_in = desk.check_in(clerk, patient_id=patient_id, provider_staff_user_id=provider)
other_check_in = desk.check_in(clerk, patient_id=other_id, provider_staff_user_id=provider)
check(client.get(cancel).status_code == 200, "opens the cancellation confirmation")
cancellation = {"encounter_id": check_in, "change_reason": "PatientLeft"}
check(client.post(cancel, cancellation).status_code == 403, "requires CSRF to cancel a check-in")
check(browser_post(client, cancel, **(cancellation | {"encounter_id": other_check_in})).status_code == 404,
      "refuses an encounter linked to a different patient")
saved = browser_post(client, cancel, **cancellation)
check(saved.status_code == 302 and saved.url == workspace
      and b"Check-in cancelled." in client.get(workspace).content, "cancels the selected check-in")
check(browser_post(client, cancel, **cancellation).status_code == 409, "refuses a repeated cancellation")
check(query("SELECT Status FROM clinical.Encounter WHERE EncounterId IN (%s, %s) ORDER BY EncounterId",
            check_in, other_check_in) == [("Cancelled",), ("CheckedIn",)], "changes only the selected encounter")

_, other_client = sign_in(Role.FRONT_DESK, search)
check(other_client.get(identity).status_code == 404, "a second session cannot use the first session's handle")
billing, denied_client = sign_in(Role.BILLING, search)
denied_client.get(search)
for url, data, operation in (
    (identity, correction, "FrontDesk_CorrectIdentity"),
    (cancel, cancellation, "FrontDesk_CancelCheckIn"),
):
    response = browser_post(denied_client, url, **data)
    # Signed in, so the refusal is the shell's Access denied page (spec 08 §9.7).
    check(response.status_code == 403 and b"have access to this page" in response.content
          and name.encode() not in response.content and "no-store" in response["Cache-Control"],
          f"Billing receives a private refusal for {operation}")
    check([row for row in events(billing) if row[2] == operation]
          == [("AccessDenied", "Denied", operation, None, None, None, None)], f"audits the {operation} refusal")

check([row for row in events(clerk) if row[0] == "Update"] == [
    ("Update", "Success", "Patient", patient_id, patient_id, None, None),
    ("Update", "Success", "Encounter", patient_id, check_in, None, None),
], "commits one minimal ledger row per correction")
