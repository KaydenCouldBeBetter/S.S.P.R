# Report pages (US-22 to US-26)

The `reports` Django app gives each role the reports in the requirements' report table and
nothing else. It calls the nine existing `rpt` procedures. The only SQL change is an optional
`@ForExport` flag on RPT-3, so the billing CSV is audited as `Export`. It adds no grants or tables.

| Report | Page | Roles |
|---|---|---|
| RPT-1 Follow-up due | `/reports/follow-up-due/` | Provider, Nurse |
| RPT-2 Blood pressure above goal | `/reports/blood-pressure/` | Provider, Nurse |
| RPT-3 Encounters for billing, with CSV | `/reports/billing-encounters/` | Billing |
| RPT-4 Signed visits missing codes | `/reports/missing-codes/` | Billing, Provider |
| RPT-5 Visit volume, table and bar chart | `/reports/visit-volume/` | Practice Manager |
| RPT-6 Who opened a patient's record | `/reports/access-by-patient/` | Practice Manager |
| RPT-7 What a staff member accessed | `/reports/access-by-user/` | Practice Manager |
| RPT-8 Security events | `/reports/security-events/` | Practice Manager, System Admin |
| RPT-9 Printable patient record | `/reports/patient-export/` | Provider, Practice Manager |

## How a run works

1. After sign-in and MFA, the view checks the role. A wrong role gets 403 and one `AccessDenied`
   ledger row whose object type is the report code (`RPT-3`, `RPT-8`, or `Reports` for the index).
   The check runs before CSRF and method checks, so a wrong-role request with a bad token is still
   recorded. The refusal carries no filters or patient data. One row is written per refused request
   from an active, MFA-verified staff member. Rate limiting those requests is out of scope.
2. The page opens with filters only. **Run report** is a CSRF-protected POST, so dates, providers and
   event types never appear in a URL or the access log, and loading a page writes nothing.
3. Django validates the filters with the same limits as SQL: RPT-3 up to 92 days, RPT-4 up to
   1,100 days, RPT-5 up to 36 months, RPT-6 to RPT-8 up to six years, and RPT-8's nine event
   types. RPT-1 allows 1 to 60 months and RPT-2 goals of 90–200 over 50–130. Dates must fall in
   2000–2099, because SQL adds a day or a month to them. Error messages never repeat a submitted
   value. Blank filters are sent as NULL, so the procedure's practice defaults apply. For example,
   RPT-2 then uses the practice's blood pressure goal instead of a value fixed in Django.
4. `reports/service.py` picks the role's runtime connection (`rt_provider`, `rt_nurse`, `rt_billing`,
   `rt_manager`, `rt_sysadmin`),
   refuses to run inside a Django transaction, binds every value as a driver parameter, and drains and
   checks every result set. The procedure writes `ReportRun` and commits before it returns rows.
5. Database errors become plain-text 403, 400, 404 or 503 responses. Driver messages are dropped.

## Billing CSV

**Download CSV** posts the same filters with `action=csv`. That request makes one RPT-3 call and
builds the file from those rows. The file is never built from an earlier page or a second read.
A text cell gets a leading apostrophe when `=`, `+`, `-`, `@`, a tab or a carriage return comes
first, or comes first after other leading whitespace. The spreadsheet then shows the original text
instead of running it as a formula. The response is
`no-store`, and its file name carries dates only.

**Audited as Export (Wave D):** the CSV request calls `rpt.usp_BillingEncounters` with
`@ForExport = 1`. In the same transaction that reads the rows, the procedure writes one `Export`
row instead of `ReportRun`. Its `Detail` holds only the filters plus `format=csv`, never patient
data. The web connection's allowlist (`audit.usp_LogSecurityEvent`) is unchanged and still can't
write `Export`. The flag lives in the procedure that only Billing may run, after its role check,
so no other caller gains a new event type. Kayden approved this SQL change.

## What "Who opened a patient's record" counts

RPT-6 lists the reads tied to one patient: chart and summary views, changes, printable record exports,
emergency access and refusals that name the patient. List screens that show several patients at once
(Today, search results, the billing list) are audited once per request under the staff member, without a
patient ID, so they appear in RPT-7 but not in RPT-6. Kayden decided on Dec 11, 2026 to keep this scope for
the lab: those lists show only the minimum needed to pick a patient, and tying each row to a patient would
need a new append-only audit table.

## Security events

The Practice Manager sees the patient's name and the emergency-access reason. The System Admin sees
the same rows with those values withheld by SQL. As a second check, the service refuses to render a
System Admin result that contains any patient value. The System Admin reaches this page from
**Security events** in the Accounts navigation.

## Clinical lists (RPT-1, RPT-2, RPT-4)

For a Provider or Nurse, a patient name submits the chart's existing `open_chart` form. The chart
opens behind its opaque session handle and writes its own view event. Billing sees RPT-4 names as
plain text. A Provider's RPT-4 starts filtered to their own visits. **Print report** opens the
browser's print dialog; the print stylesheet hides the navigation and filters and adds the report
name, run time and user.

## Visit volume (RPT-5)

The page shows a stacked bar per month, with established visits at the bottom and new-patient visits
on top. The bars are server-rendered inline SVG with no JavaScript library. The table below holds the
same numbers, with providers as columns. The procedure returns no patient identifiers.

## Choosing a patient (RPT-6, RPT-9)

Staff enter a last name and a date of birth, both required. The Practice Manager's search runs
through `api.usp_Patient_Lookup`, their only patient procedure. A Provider's runs through the existing
patient search. Both write a `Search` ledger row. Only a patient from those results can be chosen.
Each patient in the results carries its own offer: a random ID from `secrets.token_urlsafe(18)`
(144 bits) that says nothing about the patient. The patient ID and the name-and-birth-date label stay
in the encrypted server-side session under that ID, with the staff member, the report code and an
expiry five minutes out, checked on the server. Each offer is also bound to a keyed digest of the login session key that issued it, so a new session key (a password change or a session unlock) retires every earlier offer. The ID travels only in the CSRF-protected POST body,
never in a URL. The first attempt to use an offer in its session removes it, so each one works once. Unknown, used, expired,
other-user, other-session and other-report offers get the same "Choose a patient from the latest
search results." response with no patient data. Another session's attempt can't use up an offer,
because that session never holds it. A session keeps at most 200 live offers. Expired and malformed
ones are pruned on every report page request and whenever new offers are issued, and the oldest make
room beyond the cap. If an RPT-7 page lists more than 200 patients, the names past the first 200
are plain text, and the page says to run RPT-6 for them. The choice, with the label shown on the
page, is stored in the encrypted session under an opaque handle, as the chart does. The URL holds
only the handle, and a handle never works in another session. Opening the search page never retires
the handle. **Change patient** is a CSRF-protected POST that sends the handle on screen. It clears the
selection only if that handle is still current, so a stale tab can't clear a newer choice. Two
overlapping requests in the same session can still race: each loads the session before the other
saves it, so retiring the old handle is best effort, and two simultaneous posts of the same offer
can both choose its patient. For the same reason a save by an unrelated overlapping request in the same session can write back an offer that another request just used, so a used offer is guaranteed refused only once the session has been saved without that overlap. Closing this fully needs a store outside the session, such as a table. Either way the result stays in the user's own session and names the
patient the offer was made for. On RPT-7, a patient name opens RPT-6 for that patient through the same
kind of offer. A report request also removes search results and offer data that older sessions still
hold.

**What the page still shows:** after choosing, the page shows the patient's name and birth date to
the authorized staff member who chose them, as the search results did. That is expected. No offer
value, URL, log, error message or audit text carries them. An earlier version signed the label into
the offer token, which stopped changes but left the name and birth date readable in the page source
and reusable for five minutes.

RPT-6 writes `ReportRun` with the patient's ID, so reviewing a record's access log is itself on that
record's log.

## Printable record (RPT-9)

After choosing the patient, staff can enter the date the request arrived (2000–2099). It only
shows the 30-day deadline and isn't saved. The deadline is worked out before SQL runs, so a bad date
can't fail the page after the `Export` row exists. **Create printable record** runs `rpt.usp_PatientExport`, which writes one
`Export` row naming the patient. The page has no navigation and prints every field the procedure returns except
internal IDs. Medication history shows each version's own drug name and dose. Stored times print with
the time and "UTC", so same-day addenda can be told apart. Entries marked in error are labelled
with their reason, and insurance is left out. **Print or save as PDF** opens the browser's print dialog.
The PDF is made by the browser, so Django never stores a file.

## Home and navigation

Billing and the Practice Manager land on Reports after sign-in. The Practice Manager has no patient
search grant. Patient search and the chart show a Reports link only to roles that have a report.

## Verify

- `cd app && python manage.py test reports` runs the isolated service, CSV and view tests.
- `python app/tests/check_reports.py` signs in with real MFA as each role on a disposable database.
  It checks CSRF, role refusals and their ledger rows, the `ReportRun` filters, CSV contents and
  formula neutralization, the five-second report limit, and that no patient value appears in any URL.

## Known gaps against the Figma frames

- The practice name isn't shown on printed pages. It is in `app.PracticeSetting`, and no runtime role
  can read that table.
- RPT-6 has no after-hours column, and its user names don't link to RPT-7. The procedure returns
  neither the flag nor staff IDs.
- RPT-4 has no **Add codes** link: there is no web page for diagnosis codes yet.
- The RPT-1 problem filter is a code box (for example, `I10`), not a list. Nurses have no procedure
  that lists diagnosis codes.
- The patient line shows name and date of birth without the MRN. The Practice Manager's lookup
  doesn't return an MRN.
- RPT-1, RPT-2 and RPT-9 show UTC dates for visit and reading times. The procedures return UTC
  for those columns.

**Enke might ask:** "Billing downloads a CSV and emails it. How would you know?" You can't see what
happens after the download. The ledger shows who ran RPT-3, when and with which filters, and
the file holds only what that run returned. Only Billing can run it, and the file has no notes or vitals.
