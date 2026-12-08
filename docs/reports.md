# Report pages (US-22 to US-26)

The `reports` Django app gives each role the reports in the requirements' report table and
nothing else. It calls the nine existing `rpt` procedures. The only SQL change is an optional
`@ForExport` flag on RPT-3, so the billing CSV is audited as `Export`. It adds no grants or tables.

| Report | Page | Roles |
|---|---|---|
| RPT-3 Encounters for billing, with CSV | `/reports/billing-encounters/` | Billing |
| RPT-8 Security events | `/reports/security-events/` | Practice Manager, System Admin |

## How a run works

1. After sign-in and MFA, the view checks the role. A wrong role gets 403 and one `AccessDenied`
   ledger row whose object type is the report code (`RPT-3`, `RPT-8`, or `Reports` for the index).
   The check runs before CSRF and method checks, so a wrong-role request with a bad token is still
   recorded. The refusal carries no filters or patient data. One row is written per refused request
   from an active, MFA-verified staff member. Rate limiting those requests is out of scope.
2. The page opens with filters only. **Run report** is a CSRF-protected POST, so dates, providers and
   event types never appear in a URL or the access log, and loading a page writes nothing.
3. Django validates the filters with the same limits as SQL (RPT-3: up to 92 days; RPT-8: up to six
   years and the nine security event types). Dates must fall in 2000–2099, because SQL adds a day to
   the end date. Error messages never repeat a submitted value. Blank dates are sent as NULL so the procedure's
   practice-local defaults apply (RPT-3 today, RPT-8 the last 30 days).
4. `reports/service.py` picks the role's runtime connection (`rt_billing`, `rt_manager`, `rt_sysadmin`),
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

## Security events

The Practice Manager sees the patient's name and the emergency-access reason. The System Admin sees
the same rows with those values withheld by SQL. As a second check, the service refuses to render a
System Admin result that contains any patient value. The System Admin reaches this page from
**Security events** in the Accounts navigation.

## Home and navigation

Billing and the Practice Manager land on Reports after sign-in. The Practice Manager has no patient
search grant. Patient search and the chart show a Reports link only to roles that have a report.

## Verify

- `cd app && python manage.py test reports` runs the isolated service, CSV and view tests.
- `python app/tests/check_reports.py` signs in with real MFA as each role on a disposable database.
  It checks CSRF, role refusals and their ledger rows, the `ReportRun` filters, CSV contents and
  formula neutralization, the five-second report limit, and that no patient value appears in any URL.

**Enke might ask:** "Billing downloads a CSV and emails it. How would you know?" You can't see what
happens after the download. The ledger shows who ran RPT-3, when and with which filters, and
the file holds only what that run returned. Only Billing can run it, and the file has no notes or vitals.
