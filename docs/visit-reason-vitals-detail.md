# Reason for visit and more vitals (spec 08 §9.3, §9.4)

**Status:** draft. Synthetic data only. Ranges are proposals for Kayden to confirm.

## What it does

- **Reason for visit on Today.** `api.usp_Worklist_List` now returns `ReasonForVisit`: the chief complaint
  entered at intake (`clinical.Encounter.ChiefComplaint`). Today shows it in its own column, shortened to
  60 characters, or "Not recorded" before intake. Only Provider, Nurse and Medical Assistant can run the
  procedure; Front Desk never sees it.
- **Respiratory rate, pain, position and a note on vitals.** `database/14_clinical_vitals_detail.sql` adds four
  nullable columns to `clinical.Vitals`:

  | Column | Type | Rule |
  |---|---|---|
  | `RespRatePerMin` | tinyint | 4–60 breaths/min |
  | `PainScore` | tinyint | 0–10 |
  | `Position` | varchar(8) | Sitting, Standing or Lying |
  | `VitalsNote` | nvarchar(200) | not blank |

  - `usp_Vitals_Save` takes them as parameters; `usp_Vitals_List`, `vw_ValidVitals`, the summary and rooming
    reads, and the record export (RPT-9) return them.
  - The entry form has respiratory rate and pain beside the other measures, and position and the note in
    "Context".
  - The check table, vitals history, chart tiles and the visit's clinical context show them.
- A set with only respiratory rate or pain is valid. Position and the note are never enough on their own,
  so `CK_Vitals_AnyMeasurement` now counts the two new measures.

## Why this approach

- **Reason for visit.** The chief complaint already exists and is captured at intake, so the worklist only
  needs one more column from a procedure that is already audited. No new table, grant or role.
- **Vitals.**
  - Adding nullable columns keeps every existing reading valid.
  - On a system-versioned table, SQL Server adds the same columns to `history.Vitals`, so corrections keep
    their full history.
  - The script checks each step before doing it, so it is safe to run again on an existing database. A
    fresh build runs it straight after `11_clinical_tables.sql`.
  - Ranges are checked three times: in the form, in `clinical/vitals.py` and by `CHECK` constraints.
- **No new warnings** for respiratory rate or pain. Warning thresholds are clinical policy, so the values are
  recorded and shown without a "High" or "Low" badge until Kayden chooses thresholds.

## Left out (suggestions)

- **"Taken at" (editable time):** needs rules on how far back a time may go, how a back-dated reading sorts and
  audits, and the practice time zone (still deferred). Suggest: a `TakenAt` parameter limited to the
  encounter's day, defaulting to now, with the original entry time kept in history.
- **Respiratory-rate and pain warnings:** for example, a respiratory rate under 10 or over 24 in adults as
  "Check". Needs a clinical decision.
- **The emergency (break-glass) chart** still shows the original vitals only. Adding the new columns there
  is one select and one template, but it changes an audited emergency read, so it is left for review.
- **Reason for visit at check-in** (Front Desk entering it) and on the visit note header.

## One question Prof. Enke might ask

*Why can a Medical Assistant see the chief complaint on Today when Today was "queue data only"?* The MA
already reads and edits the chief complaint during rooming. Showing it on Today lets staff pick the right
patient without opening each chart, which is fewer chart opens and fewer audit rows, not more access. Front
Desk can't run the procedure at all.
