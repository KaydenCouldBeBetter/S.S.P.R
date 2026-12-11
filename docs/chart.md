# Patient chart summary (US-16)

Clinical search results open the patient chart by POST. The chart and rooming
views share an opaque handle held in the authenticated session. Opening
another patient replaces the current selection. Medication, allergy and
problem tabs show current values from the same audited projection.

| Role | Procedure | Result sets | Audit |
|---|---|---|---|
| Provider, Nurse | `api.usp_Patient_GetSummary` | Patient, active problems, current medications, active allergies, latest review stamps, latest valid vitals, latest signed visit, its addenda and diagnoses | `View / PatientSummary` |
| Medical Assistant | `api.usp_Patient_GetRoomingView` | Patient, current medications, active allergies, active problems, latest valid vitals, last signed plan | `View / RoomingView` |
| Other staff | None | HTTP 403 | `AccessDenied / PatientChart` with no patient data |

Each runtime call binds the actor and patient ID and drains the expected
rowsets in order before rendering. SQL writes and commits the audit before
returning its results. An unknown or superseded handle yields HTTP 404.

## Allergy display (spec 08 §6)

The banner's second line and the Allergies card show one of three states, worked out in
`patients/templatetags/sspr_ui.py` (`allergy_view`) from the rowsets above, with no extra query:

| State | When | Shown as |
|---|---|---|
| Recorded | One or more active allergies | One badge each, most severe first; Critical if severe or anaphylaxis, else Warning. Over three: the two most severe and "+N more" |
| No known allergies | None active, and the latest review came after every allergy change | Neutral badge with a check, "reviewed Mon D, YYYY" |
| No active allergies, not confirmed | None active, but an allergy was added, changed, made inactive or marked in error after the latest review | Warning badge, "list changed after the Mon D, YYYY review"; the tab asks for a new review |
| Allergies not recorded | None active, and no review stamp | Warning badge; the tab asks staff to record allergies or "No known allergies" |

A **severity conflict** is an anaphylaxis reaction recorded with a severity other than Severe. The banner
then shows a warning with a link to that row on the Allergies tab (`#allergy-<id>`), where it is highlighted.
The Medical Assistant's rooming projection has no review stamps, so an MA sees "not recorded" rather than
"No known allergies" for a reviewed empty list: the safe direction (ask again), noted as a data gap. On the
Allergies tab the list read has the stamp, so the banner uses it there and agrees with the page.

The summary procedure returns `ChangedSinceReview` with each review stamp: whether any allergy row (active,
inactive or entered in error) changed at or after it, from the temporal `ValidFrom`. The Allergies tab works
out the same thing from each row's `LastChangedAtUtc`. The stamp keeps whole seconds, so a change within a
second of the review counts as after it (the safe direction).

**Enke might ask how "No known allergies" is confirmed without a column for it.** A review of the allergy list
with the patient that leaves it empty is the confirmation; the stamp names who reviewed it and when. A review
only confirms the list it saw: if an allergy is removed or marked in error afterwards, the empty list was never
reviewed, so it shows as not confirmed until someone reviews it again.

**Enke might ask why MA gets a separate procedure.** The MA route gets
the SQL-granted rooming projection. The note body, assessment and addenda
never reach that view.

## Verification

Run `python app/manage.py test patients clinical` and, after the disposable
setup, run `python app/tests/check_vitals.py` with `DB_NAME=db_lab2_test` and
`DJANGO_SETTINGS_MODULE=config.settings.validation_local`. The live script
checks role-specific views, chart auditing, handle binding, and the
two-second response target on a synthetic chart.

1. As a Provider or Nurse, search for a synthetic patient with a signed
   visit. Open the name and verify the banner, active lists, review stamps,
   latest valid vitals and signed note. Follow the Vitals tab and return via
   Chart summary.
2. As an MA, open the same patient. Verify that the last plan is available
   and the note, assessment and addenda are absent.
3. As Billing, request the chart URL and verify a 403 and
   `AccessDenied / PatientChart` ledger entry. In another clinical login,
   open a chart handle copied from the first login and verify a 404.

The Wave C summary frames guide the layout. Visit-note editing, takeover,
list mutations and dose history are separate stories. The summary uses
the existing result sets. Flags for reconciliation and amendment counts
are pending their corresponding contracts.
