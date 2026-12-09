# Encounter intake and reconciliation flags

## US-12 intake contract

Medical Assistants and Nurses enter the required chief complaint (500 UTF-16
code units) and optional intake notes (2,000) when an encounter is CheckedIn
or Roomed. Providers read both fields. Front Desk, Billing, Practice Manager
and System Admin have no intake access.

`api.usp_Intake_Get` takes actor, encounter and optional client IP. It commits
an audited `View/Encounter` before returning one row with `EncounterId,
PatientId, Status, ChiefComplaint, IntakeNotes, RowVersion`. Kayden approved
using the temporal `ValidFrom` (UTC `datetime2(3)`) as `RowVersion` on the
existing Encounter schema. Django sends the complete millisecond token in
the save form. Encounter selection uses a CSRF-protected POST and is stored
against the active patient handle. On conflict, the page shows the saved
snapshot alongside the user's draft. A deliberate retry uses the version of
the displayed snapshot and still checks for intervening writes.

`api.usp_Intake_Save` takes actor, encounter, expected version, both texts, an
optional 200-unit change reason and optional client IP. It locks the encounter,
checks status and version, writes an `Update/Encounter` audit event, and
updates the fields and temporal modifier metadata in one transaction. It
returns no rowset. A stale token or an update that cannot advance the period
start raises 50004. InProgress, Signed and Cancelled encounters reject saves
with 50005. Those states and the two rooming states exhaust the existing
Encounter status constraint. Reads remain available after rooming closes.

Missing encounters return 50003, invalid input returns 50006, and a caller
transaction returns 50002. Success audit details are empty. A rejected save
commits no success audit. Role refusals follow the grant and durable denial
rules below.

## US-13 flag contract

| Procedure | Roles | Inputs after actor | Committed result and audit |
| --- | --- | --- | --- |
| `api.usp_Flag_Raise` | MA, Nurse, Provider | Patient, optional encounter, Medication/Allergy type, optional matching item, note, optional client IP | One row with `NewFlagId`. `Create/ReconciliationFlag` names the new flag. |
| `api.usp_Flag_List` | MA, Nurse, Provider | Patient, include resolved (default false), optional client IP | One rowset ordered by newest raise time and ID. `View/ReconciliationFlag` names the patient. |
| `api.usp_Flag_Resolve` | Nurse, Provider | Flag ID, resolution note, optional client IP | No rowset. `Update/ReconciliationFlag` names the flag. |

List columns in order are `FlagId, PatientId, EncounterId, FlagType, MedicationId,
AllergyId, LinkedItemName, Note, RaisedByStaffUserId, RaisedByName, RaisedAtUtc,
ResolvedByStaffUserId, ResolvedByName, ResolvedAtUtc, ResolutionNote`.

A flag can document a newly reported item with no linked ID. A supplied
encounter or item must belong to the supplied patient. A linked medication
or allergy must be active at creation. The two notes are required
for their respective actions and limited to 500 UTF-16 code units each. A second
resolution fails with 50005. Invalid input or mismatched links fail with 50006,
missing targets with 50003, and caller transactions with 50002. All success
audit details are empty. A rejected write leaves no success audit event.

Front Desk, Billing, Practice Manager and System Admin cannot call the flag
procedures. The UI logs role refusals through the existing denial logger. SQL
logs durable AccessDenied when a caller who has EXECUTE presents an actor
whose role is ineligible or mismatched. SQL permission errors for principals
without EXECUTE occur before the procedure body runs. MA may raise and list
flags and cannot resolve them or edit medication and allergy entries.

## Acceptance checks

Verify each execute grant and denial, same-patient links, the committed
read/write audit rows, temporal resolution history, concurrent or repeated
resolution, and a second setup run. Kayden verifies the clinical workflows with
synthetic patients and records acceptance separately from automated tests.

### Kayden’s walkthrough

Use a synthetic patient with a CheckedIn encounter and an active medication.

1. Sign in as a Medical Assistant. Open the patient's chart, then Vitals.
   Select the checked-in encounter if there is more than one. Enter a chief
   complaint and intake notes, select **Save intake**, then reload. Both values
   should persist. Open the same intake in two browser tabs, save in the first,
   and submit the old form in the second. Expect a conflict showing the first
   tab's saved values alongside the second tab's draft. Use **Reload saved
   intake** to discard the draft or **Save my changes** after comparing both
   versions while rooming remains open.
2. Sign in as a Provider and open the same encounter through **Visits**.
   The saved complaint and notes should be visible. In Vitals the Provider
   should see read-only intake. Repeat the save flow as a Nurse and confirm
   that an InProgress, Signed or Cancelled encounter has no intake save form.
3. As the Medical Assistant, open **Medications** and choose **Flag a difference**.
   Select the medication and enter what the patient reports. The medication
   list should have no add or change controls for the MA. On **Summary** and
   **Vitals**, the flag should show its item, note, author and time with no
   resolution controls. Repeat with a newly reported allergy using the
   **No item on the list** option.
4. As a Nurse, open the same patient's summary, expand **Resolve flag**, enter
   a resolution note, and submit. The resolved flag should disappear from both
   open panels, while the other flag stays visible. As a Provider, resolve
   the remaining flag and confirm both panels have no open flags.
5. As Billing, use the normal search path and confirm that clinical actions
   are unavailable. In the disposable SQL evidence, check that each refused
   role and the MA resolution refusal produce patient-free web denial events
   when routed through their protected actions.

### Visual references

Wave C PC4 (59:104) informs the encounter status, chief complaint, optional
notes, and secondary **Save intake** control above vitals. PC18 (64:880)
informs the flag form, including the chart banner, type radio buttons,
linked-item picker, report text, and primary send action. The picker groups
items by type and includes a no-item option. The form follows the table's
500-unit limit. The open panel and inline resolve action use the existing
chart card and disclosure controls.

### Integration note

The existing Front Desk cancellation procedure checks for vitals, a visit
note, or active diagnosis codes before allowing cancellation of a CheckedIn
encounter. It does not check the two intake fields. If intake alone should
prevent cancellation, extend `api.usp_Encounter_CancelCheckIn` under a separate
change to check those fields while holding its existing encounter lock.

### Implementation notes

| Location | Purpose and design | Question Prof. Enke might ask |
| --- | --- | --- |
| `database/36_api_intake_flags.sql` and `51_grants_intake_flags.sql` | Separate intake edits, flag creation and resolution by role. SQL owns the clinical changes and audit transactions. | How does the temporal period start prevent a second save from an old form? Why is a flag-create audit written after insertion? |
| `app/clinical/intake.py` and `flags.py` | Validate submitted fields and call the procedures through role-specific autocommit connections. | Why does flag resolution first read the patient's flags, and how does SQL still prevent duplicate resolution? |
| `app/clinical/rooming_views.py`, `chart_views.py`, `visit_views.py` and `flag_views.py` | Scope the forms and projections to the existing patient and visit workspace, with audited server-side role refusals. | How do the workspace views decide which encounter IDs belong to the current patient? |
| `database/tests/t10_permissions.sql`, `t31_intake_flags.sql` and `app/tests/check_api.py` | Verify grants, native input limits, denial outcomes, temporal history and the ledger under runtime roles. | Why does a login without EXECUTE receive 229 before the procedure can audit the refusal? |
| `app/clinical/test_intake_flags.py` and `app/tests/check_vitals.py` | Check service contracts without SQL and exercise the normal MFA-gated routes with real SQL connections. | Which check distinguishes a hidden button from a real server-side denial? |

The US-12 walkthrough exercises SC11 and NFR-15 input validation. The US-13
walkthrough exercises SC2 and NFR-11 minimum necessary access under
45 CFR 164.502(b).
