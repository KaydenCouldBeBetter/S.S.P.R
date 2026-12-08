# Problem list (US-19)

Open Problems from a synthetic patient chart. Providers can search active
diagnosis codes, add a problem with an onset date, edit its onset or comment,
and resolve it with a date. Resolved entries move into the history section.
Nurses and Medical Assistants can read both sections.

`Problem_List` returns all statuses and records an audited view. The Provider
search sends the term in a CSRF-protected POST. `DiagnosisCode_Search` records
the search without its terms. `Problem_Save` receives the session's patient ID
and the original row version on updates, and returns the saved problem ID.
Changed rows and their create or update audit commit together. Django audits
refused writes without placing patient fields or search terms in the event.

**Enke might ask how a resolved diagnosis stays on record.** Resolution sets
the status and date on the original row. The active section omits it, the
history section shows it and SQL Server preserves the earlier temporal version.
Onset and comment edits send no change reason because US-19 does not require one.

## Manual acceptance

Sign in as a Provider, open a synthetic chart and search Problems for
`I10`. Add a problem with an onset date, then resolve it with a later date.
Verify the active table omits that item and the history still shows both dates.
As a Nurse, open the same chart and see the history with no edit controls.
A direct, CSRF-valid write attempt returns 403 and records an
`AccessDenied / Problem` event.

Run the isolated `clinical patients` tests and
`DB_NAME=db_lab2_clin .venv/bin/python app/tests/check_problems.py` with the
disposable SQL Server setup and local environment described in
[Medication and allergy reconciliation](clinical-lists.md).
