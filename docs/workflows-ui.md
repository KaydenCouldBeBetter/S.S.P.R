# Search, Today, vitals and check-in screens (spec 08 §9.3, §9.4, §9.8)

This change is presentation only. Every screen still calls the same stored procedures as before, with the
same parameters, so nothing about auditing or the role matrix changes. Where the design needs data the
procedures do not return, the screen leaves it out; those items are listed at the end for Kayden to decide.

## Patient search (03)

- The page is "Find a patient". It keeps one POST form, so names, dates of birth and phone numbers never
  reach the URL or browser history, and the server never logs them.
- **Phone in any format.** `PatientSearchForm.clean_phone` accepts `(202) 555-0101`, `202.555.0101` or
  `+1 202-555-0101` and passes only the 10 digits on. It still refuses look-alike digits from other scripts,
  letters and anything that is not 10 digits after an optional leading 1.
- Results: "N patients match ‘X’". When two results share a last name, a Warning badge says
  "Similar names — confirm date of birth". Names read `LAST, First`, dates of birth read `Mon D, YYYY (age y)`,
  phones read `(202) 555-0101`. Clinical roles get "Open chart"; Front Desk gets "Open check-in".
- Emergency-access search uses the same filter bar and result formatting.

## Today (02)

The header shows "Updated h:mm" (the time the page was built, shown in the workstation's clock) next to
Refresh. There is no auto-refresh.

## Vitals (06a, 06b)

- Vitals now sit inside the chart, with the patient banner and the Vitals tab marked current.
- The vitals page's patient read (`clinical/vitals.py` `rooming_patient`) carries no allergies, so the banner says
  "Allergies are not shown on this page" with a link to the Allergies tab. It never shows "none" or a blank.
- Entry (06a): units sit inside each box (the unit is also in the label for screen readers); blood pressure
  is one group; pregnancy context and the room-air box form a "Context" row; the last saved weight and
  height show under their boxes. Errors still come from the same form and appear in the error summary.
- Check step (06b): still appears only when `reading_warnings` returns a warning that needs confirmation,
  and still uses the single-use receipt. It now shows Measure | Today | Last, with a one-word badge ("High",
  "Low", "Check") beside the value that caused it. The full warning sentences stay above the table.
  The Last column reads the same audited history list the entry page already reads.

## Check-in (07, Front Desk)

- The page uses the patient banner without an allergy line (Front Desk sees no clinical data).
  The banner's sex and MRN come from the same Front Desk patient read the correction page already uses.
- Left: "Confirm identity" (instructions, the provider choice, Check in, Cancel check-in, and the link to
  correct date of birth or sex). Right: Contact details and Insurance as read-only summaries, each with an
  "Update" disclosure holding the existing form.
- Insurance member IDs show as `•••• 4821` in the summary and in the "Update insurance" label. The edit form
  inside the disclosure still holds the full ID (Kayden's decision): Front Desk's job is to correct insurance,
  so the full ID is the minimum necessary for that task, on a `no-store` page reached only by Front Desk.

## Deferred: needs new data or a procedure change (Kayden's call)

- Search columns Sex, MRN, Last visit and Status, and "Check in" only for patients with a visit today.
- Today: encounter id, completion details, and counts on both scope links. (Reason for visit is now built:
  see `visit-reason-vitals-detail.md`.)
- Vitals: "taken at" (respiratory rate, pain, position and notes are now built); allergies on the vitals
  banner (needs either the rooming procedure to return them or a second audited read per page view).
- Check-in: "identity confirmed" and "photo ID seen" checkboxes (spec §9.3 makes the first required; not
  built: it needs new columns, procedure parameters and a server-side rule, so check-in still relies on the
  instructions on the card), reason for visit at check-in, appointment time, email, contact "confirmed" date
  and insurance "verified this year".

## One question Prof. Enke might ask

*Why accept a phone number with dashes when the procedure wants 10 digits?* The form, not the procedure,
does the clean-up: it allows only ASCII digits and a few separators, strips them, and passes exactly 10
digits as a parameter. The stored procedure's contract and its validation are unchanged.
