# Visit notes (US-17)

Open Visits from a synthetic patient's chart and choose an encounter. The
encounter selection is bound to the patient and login session. Visit URLs
use opaque handles, and transport form values in POST bodies. The session
retains up to five visit handles for the selected chart. If a handle
expires from the list, reopen that visit from Visits.

| Action | Procedure contract | Committed ledger event |
|---|---|---|
| Open visits or a note | `Encounter_List` lists the patient's encounters. `Encounter_Get` supplies the assigned provider and signature. `Note_Get` returns the note and binary version, dated addenda, then diagnoses and their correction status. | View of EncounterList, Encounter or EncounterNote |
| Save a draft | `Note_Save` binds the original RowVer or NULL for a new draft and returns NewRowVer. | Create or Update of EncounterNote |
| Save or correct a diagnosis | `DiagnosisCode_Search` finds active codes. `EncounterDiagnosis_Save` takes a code, position and a change reason for signed visits, and `EncounterDiagnosis_MarkError` takes a code and reason. | Search of DiagnosisCode, Create or Update of EncounterDiagnosis |
| Sign | `Encounter_Sign` binds the NoteRowVer shown on review. | Update of EncounterSignature |
| Take over | `Encounter_TakeOver` takes the displayed provider's ID and a reason of 10 to 200 characters for an unsigned, open visit. | EncounterTakeover of Encounter |
| Append to a signed visit | `Addendum_Add` takes the text and returns the new addendum ID. SQL timestamps it. | Create of EncounterAddendum |

D8 and D8a leave ownership and state checks to SQL. Before signing, the
assigned Provider writes the note and diagnoses and signs the encounter.
Another Provider can take over an unsigned visit with a reason. After
signing, Providers can correct diagnosis codes and append dated addenda.
A reason is required when adding or moving a signed visit's diagnosis. The
diagnosis change retains that reason, and the ledger omits its text.
Nurses can read this workspace. Medical Assistants and Billing are
refused. The application audits role and workspace refusals. SQL audits
ownership refusals with the procedure's existing event fields.

The separate review page shows the saved note, assessment, plan and active
diagnosis codes. Its five-minute receipt binds the login, visit and reviewed
note version. SQL locks that note version when signing. Diagnosis
corrections have their own history and audit, and the signature procedure
does not version the diagnosis list. Marking a diagnosis in error also
uses a single-use receipt tied to the exact correction reason. The addendum
form claims its own 30-minute receipt before appending, so repeated submissions
from the same form produce one addendum.

The Wave C pages use the chart's Visits list to select an encounter. The
note procedures return check-in and signature times. The mockup also
shows intake text, roomed time and draft-save time, which these
procedures do not return.

**Enke might ask what happens if the assignment changes after a page is
loaded.** The page uses assignment to display controls. The stored
procedure checks the acting Provider and the current encounter state in
its own transaction before it commits a write. Takeover compares the displayed
provider with the current assignment while holding the encounter lock. A
stale takeover returns HTTP 409 and leaves the current assignment in place.

## Current limits

- Marking a diagnosis in error has no separate cancelled-encounter check inside its existing procedure.
- Clinical-list future-date validation uses the server's UTC date. It does not use the clinic time zone.
- A lookup POST from a Provider without code edit controls still runs the reference search. The page hides its results.
- The allergy duplicate-key error path (SQL Server 2601) is covered by a unit test with a simulated driver error. The live check covers SQL's duplicate-allergen conflict.
- Unused receipts remain in `django_session` after expiry until Django's `clearsessions` command removes them.

## Verify

Apply the numbered `database/32_api_encounter.sql` procedures with this
version of the application so takeover callers and SQL agree on the
required expected-provider parameter.

Load the local environment and run `manage.py test clinical patients`
from `app/`. On the disposable SQL Server database run
`DB_NAME=db_lab2_clin .venv/bin/python app/tests/check_visit_note.py`.

For manual acceptance, as the assigned Provider, open a synthetic unsigned
visit, save the draft, find and add a diagnosis, and open Review and sign.
As another Provider, open the visit and confirm the draft is read-only.
Take over with a synthetic reason and verify the edit and sign controls
appear. Sign the saved draft and verify the note is locked. From the first
Provider's session, reopen the signed visit, correct a code and add an
addendum. Confirm the addendum displays the author and time. As a Nurse,
verify the note opens without write controls. As an MA or Billing, the
visit-note workspace returns a refusal and records AccessDenied.
