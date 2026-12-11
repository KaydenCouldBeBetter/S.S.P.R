# Practice settings (US-30)

Practice Manager can view and save the seven seeded settings in
`app.PracticeSetting`. No other role can read or save them. System Admin has no read access either, by
Kayden's decision on Dec 11, 2026: the settings are clinical and business choices, not system
administration. The practice name is editable and the application
header remains DB Lab 2. The provider list comes from active staff accounts.
The page shows the 20 most recent changes from temporal history.

`api.usp_PracticeSetting_Get` returns, in order, the 32-byte version, seven
key/value rows, time-zone names supported by the SQL Server, active provider
names and credentials, and recent setting changes with their time and author.
It commits a View/PracticeSetting audit event before returning results.
`api.usp_PracticeSetting_Save` takes the version and a JSON object containing
exactly the seven allowed keys with string values. Both procedures take
`@ActingUserId` and optional `@ClientIp`. Save returns no result sets.

The save validates the name (1–120 UTF-16 units), a catalog time zone,
same-day office hours (HH:MM, opening before closing), follow-up months
(1–24), systolic goal (90–200) and diastolic goal (50–130, below systolic), the ranges `rpt.usp_BloodPressureAboveGoal` accepts.
The BP bounds match the report procedure, so a saved goal can never make RPT-2 fail. Save holds update locks
on the settings while comparing the version and writing changed rows.
SQL records one Update/PracticeSetting event for each accepted submission.
A submission of unchanged values produces no new temporal versions. Both
audit events have NULL patient ID, object ID and Detail. Access failures go
through the shared actor guard or Django's security event writer. Neither
procedure grants execution to other roles. A stale version returns 50004,
invalid values return 50006, and a missing seeded setting returns 50005.

**Enke might ask:** Why save the whole form in one procedure? Validating the
paired values together and committing them once prevents a report from
reading a change with only one of the office-hour or blood-pressure fields
updated. A version from the read stops one manager from overwriting changes
made since the form opened.

## Acceptance

- Verify the manager grants and role denials, invalid inputs, no partial save,
  stale form, settings history and audit entries.
- Exercise the page and save through real MFA and CSRF.
- Kayden can sign in as synthetic Practice Manager (lmercer), open **Settings**,
  change the practice name and follow-up interval, then reload. Expect the saved
  values, the DB Lab 2 header, an unchanged provider list, and both changes in
  Recent changes. Open two copies before editing and confirm the second save
  reports a conflict. As Front Desk (rfontaine), open the settings URL and expect
  a denial.
