# Test log

Requirements were approved by Prof. Enke (recorded Dec 6). Manual role acceptance is not yet recorded. All data is synthetic.

## Sprint 1 (database), Wed Dec 2, 2026

Local only: SQL Server 2025 CU11 container under rootless Podman on Fedora 44, ODBC Driver 18,
Python 3.13, Django 6.1.4.

### Exit test

`./scripts/verify_empty_server.sh`: two rounds, each on a brand-new server with no data volume. Each round
built `db_lab2`, ran the same build again, then built and tested `db_lab2_test`. **Passed**; both rounds
reported 328 passed, 0 failed. The run takes under two minutes (US-29 and NFR-17 allow 30 minutes).

### Suites (328 checks, 0 failed)

| Suite | Checks | What it shows | Requirement | HIPAA |
|---|---|---|---|---|
| `tests/t10_permissions.sql` | 59 | Grants equal the access matrix with nothing extra; 360 role and procedure cells checked by execution; no direct table access | NFR-05, NFR-11 | 164.308(a)(4), 164.312(a)(1), 164.502(b) |
| `tests/t20_integrity.sql` | 33 | Table shapes; constraints reject bad data; entries in error; audit rows can't be updated or deleted, even by `dbo` | NFR-06, NFR-10 | 164.312(b), 164.312(c) |
| `tests/t21_api_security.sql` | 16 | Wrong role, disabled, unknown and missing user denied and logged; caller transactions refused; internal objects out of reach; web sign-in logging limited | US-02, NFR-06 | 164.308(a)(3)(ii)(C), 164.312(b) |
| `tests/t30_history.sql` | 4 | Every medication version, with its user and reason; row version changes | US-18, NFR-10 | 164.312(c) |
| `tests/t40_seed.sql` | 8 | 1,000 patients, 5,000 encounters, fictional contact ranges, data for reports | NFR-16 | |
| `app/tests/check_signin.py` | 13 | Authenticator enrollment and two-step sign-in without an email column; sign-up closed; `web_app` can't delete accounts | US-06 (groundwork), NFR-02 | 164.312(d) |
| `app/tests/check_api.py` | 182 | All 36 `api` and 9 `rpt` procedures through real role sign-ins: results, refusals, stale saves, take-over, entries in error, break-glass, reports, audit rows | US-07 to US-11, US-14 to US-20, US-22 to US-26 | 164.312(a)(2)(ii), 164.312(b), 164.312(c), 164.502(b) |
| `app/tests/check_performance.py` | 13 | Timings below | US-07, US-16, NFR-16, NFR-18 | |

### Timings

About 1,000 patients and 5,000 encounters, measured at the database call on this machine. Limits: screens
2,000 ms, reports 5,000 ms.

| Call | Calls | Median | Slowest |
|---|---|---|---|
| Search by partial last name and birth date | 30 | 4 ms | 8 ms |
| Search by two letters | 5 | 5 ms | 6 ms |
| Patient summary | 40 | 4 ms | 51 ms |
| Rooming view | 40 | 3 ms | 6 ms |
| RPT-1 follow-up due | 3 | 17 ms | 19 ms |
| RPT-2 blood pressure above goal | 3 | 34 ms | 34 ms |
| RPT-3 billing, three months | 3 | 83 ms | 86 ms |
| RPT-4 missing codes, two years | 3 | 21 ms | 22 ms |
| RPT-5 visit volume, 25 months | 3 | 122 ms | 123 ms |
| RPT-6 access by patient | 3 | 6 ms | 6 ms |
| RPT-7 access by user | 3 | 13 ms | 14 ms |
| RPT-8 security events | 3 | 10 ms | 10 ms |
| RPT-9 export of the longest chart | 3 | 6 ms | 8 ms |

### Found and fixed during the sprint

| Finding | Fix |
|---|---|
| Audit rows for new medications, allergies, problems, vitals, insurance and list reviews didn't record the new entry's ID. All tests passed at the time; found on rereading | Row written after the insert, same transaction; test added |
| With implicit transactions on, a caller's rollback could have erased audit rows | Every procedure turns the setting off; tested through a real sign-in |
| The permission test stayed impersonated after a successful call, giving false failures | Calls run inside a procedure; the test stops if it doesn't return to its own user |
| A report test registered a look-alike patient on re-runs and was correctly blocked | The test gives an override reason |
| `HAS_PERMS_BY_NAME` reports `INSERT` on temporal history tables without any grant | Confirmed not real access: inserts fail with 13559, or 229 with versioning off. The test tries the insert instead |

### Not tested

Azure SQL Database and App Service; the MacBook container; many users at the same moment (stale saves were
tested one after another); cancelling a read partway; ledger digest verification; backup and restore; any web
page; lockout and idle timeout (Sprint 2). Authenticator secrets aren't encrypted until the Sprint 2 adapter.
Diagnosis code wording hasn't been checked against the CDC list.

## Sprint 2 staff administration, Sun Dec 6, 2026

Automated verification ran on Apple Silicon macOS with Django 6.1.4, ODBC
Driver 18, and Docker SQL Server. The isolated first-sign-in, authentication,
and staff-admin suites passed 12, 12, and 14 tests. The patient suite passed
22 tests. The Mac run of `./scripts/setup_local.sh db_lab2_test` passed
392 checks, including 42 staff checks. The supported Fedora run remains open.

The staff checks cover one-time password handoff, first-use sign-in,
transactional audit rollback, password change and MFA enrollment, target
unlock and disable, private account search, and a logged Billing refusal.

## Sprint 2 reports: all nine report pages, Tue Dec 8, 2026

Same Mac environment and disposable `db_lab2_rpt` database. `manage.py test patients clinical reports`
passed 171 tests and `app/tests/check_reports.py` passed 86 checks (after merging the RPT-3 Export
audit from reports-core), with every report page under
0.3 s. This includes the review fixes: CSV cells with whitespace before a formula marker, role
refusals logged before CSRF, signed patient offers refused across sessions, Change patient as a
CSRF-protected POST that can't clear a newer selection from a stale tab, and percent-decoded checks of
every link and form target. The checks covered RPT-1, 2, 4, 5, 6, 7 and 9 for their roles, refusals for other
roles, chart links for clinical roles only, the opaque patient handle, and one `Export` row per
printable record. Fedora/Podman and a manual browser walkthrough, including printing to PDF, have not
been run.

## Sprint 2 reports: billing and security events, Tue Dec 8, 2026

On Apple Silicon macOS with Docker SQL Server 2025 and ODBC Driver 18, on the disposable
`db_lab2_rpt` database: `manage.py test patients clinical reports` passed 145 tests and
`app/tests/check_reports.py` passed 42 checks (RPT-3 and RPT-8 under 0.3 s each). This includes
the review fixes for formula cells after whitespace and logged role refusals before CSRF. After the
approved RPT-3 `@ForExport` change, the CSV writes one `Export` row. On that database, copies of
`check_api.py` (189, including the new Export checks), `check_performance.py` (13) and the SQL
suites t10 (59), t20 (33), t21 (16), t30 (4) and t40 (8) passed with only the database-name guard
changed. Copies of the
patient search, staff admin, vitals, front desk, registration and sign-in checks also passed against
that database. The CSV is audited as `Export` through RPT-3's `@ForExport` flag (see `docs/reports.md`).
Fedora/Podman and a manual browser walkthrough have not been run.

## Sprint 2 reports: opaque patient offers, Tue Dec 8, 2026

Same Mac environment (Docker SQL Server, ODBC Driver 18, Django 6.1.4) on the disposable
`db_lab2_handle` database. `manage.py test reports patients clinical accounts` passed 208 tests and
`app/tests/check_reports.py` passed 88 checks, with only the database-name guard changed in a scratch
copy. The checks cover offers that are random IDs with no name or birth date, single use, replay,
expiry, other-user, other-session and other-report refusals, the 200-offer cap and pruning, and the
search, RPT-7 and RPT-9 choosing flows. No SQL changed. Fedora/Podman and a manual browser
walkthrough have not been run.

## Acceptance by hand

No manual story acceptance is recorded yet.

| Date | Story | Check | Result | By |
|---|---|---|---|---|
| | | | | |

## Encounter intake and reconciliation flags (US-12, US-13), Dec 8, 2026

Automated evidence for `sprint2/intake-ma-flags` implementation commit
`75fa471` on Apple Silicon macOS, Docker SQL Server 17.0.5065.9, ODBC Driver
18, Python 3.14.7 and Django 6.1.4. Serialized runs targeted only
`db_lab2_intake`, using a scratch sqlcmd shim and adapted disposable guards.

- `./scripts/setup_local.sh db_lab2_intake --reset` and the same command
  without `--reset` each passed 769 checks with zero failures, including
  all 432 t10 permission cells. The t31 supplementary-character check
  caught an intake normalization issue in an earlier run. Both final
  runs passed with binary comparison for that normalization.
- `python app/manage.py test clinical.test_intake_flags` passed 14 tests.
  `python app/manage.py test patients clinical` passed 148 tests using the
  scratch SQLite settings. Both emitted the repository's Axes W006 warning.
- `DJANGO_SETTINGS_MODULE=config.settings.validation_local python app/tests/check_vitals.py`
  passed 59 live checks. It exercised intake save and stale refusal, the
  Provider intake view, flag submission with CSRF, MA resolution denial
  and removal from both open panels. `findstatic patients/flags.css --first`
  resolved the stylesheet.

Fedora/Podman verification and Kayden's manual role acceptance are pending.
The walkthrough is in [Encounter intake and reconciliation flags](intake-flags.md).

### Intake and flag review follow-up

Implementation commit `3c81f72` was verified on the same macOS, Docker and ODBC
setup. The shared lock covered the full setup rerun and all five live suites on
`db_lab2_intake`. Only the scratch copy's database guards were adapted.

| Command | Passed |
| --- | ---: |
| `./scripts/setup_local.sh db_lab2_intake` | 771, including all 432 permission cells |
| `python app/tests/check_visit_note.py` | 101 |
| `python app/tests/check_clinical_lists.py` | 48 |
| `python app/tests/check_problems.py` | 35 |
| `python app/tests/check_reports.py` | 86 |
| `python app/tests/check_vitals.py` | 62 |
| `python app/manage.py test patients clinical reports` with scratch SQLite settings | 210, including 16 focused intake and flag tests |

The live commands used `config.settings.validation_local`. SQL checks verified
trailing supplementary characters in both stored flag notes and rejection of
discontinued medications and inactive allergies. The rooming checks verified
opaque redirects and the comparison of saved intake and the submitted draft.
An initial t31 run exposed a transaction left open by the test catch block.
The harness now rolls it back between expected failures. All final checks passed.

### US-21 and US-27 · Amendments and Today · Dec 8, 2026

Mac Apple Silicon, Docker SQL Server 17.0.5065.9, ODBC Driver 18, Python
3.14.7 and Django 6.1.4. SQL at `7ec5b2c` and Django at `160ddb7`, based on
`origin/main` at `2a77562`. Serialized Mac scratch copy of
`scripts/setup_local.sh db_lab2_amend` passed 755 checks on rerun, including
63 slice-specific assertions and 416 permission cells across 52 procedures.
The earlier clean setup passed 754 checks before the whitespace-only input
case was added. The initial scratch shim stopped before creating the database
until it forwarded the required SQLCMD variables.

`python app/manage.py test clinical patients reports` passed 205 isolated
tests. On the same disposable SQL Server, `app/tests/check_visit_note.py`
passed 101 checks, `app/tests/check_vitals.py` passed 44, and
`app/tests/check_reports.py` passed 86. A scratch Django client run passed 37
checks through MFA, Today, chart selection and a linked amendment, including
the wrong-role audit rows and a repeated submission. The pre-existing
`axes.W006` warning appeared. Fedora/Podman and Kayden's dated browser
walkthrough remain open. See [the role acceptance steps](amendments-worklist.md#manual-acceptance--kayden).

### Dec 9, 2026 · Findings fixes on Fedora

Fedora, rootless Podman, SQL Server 2025 CU11, ODBC Driver 18, Django 6.1.4. Branch `fix/csrf-referrer`,
based on `4ff3164`; run on the working tree before it was committed.

| Check | Passed | Failed |
| --- | ---: | ---: |
| `./scripts/setup_local.sh db_lab2_test` | 842 | 0 |
| `manage.py test accounts patients clinical reports` (scratch SQLite settings) | 243 | 0 |
| `app/tests/check_reports.py`, `check_vitals.py` (`db_lab2_test`) | 88, 62 | 0 |
| `check_visit_note.py`, `check_clinical_lists.py`, `check_problems.py` (`db_lab2_clin`) | 101, 48, 35 | 0 |
| `auth_audit_test`, `first_signin_password_test`, `session_lock_test`, `staff_admin_test`, `staff_home_test` | 12, 12, 17, 14, 10 | 0 |

The `axes.W006` warning still prints. Lockout is by username on purpose; allauth limits password failures by address.

**CSRF (F1).** Headless Chrome and Firefox posted `Origin: null` under `no-referrer` and the real origin
under `same-origin`. The new test fails against the old templates.

**Backups.** On `db_lab2_test`: point-in-time restore to the middle value of three, with a newer full backup
present; then the same restore on an empty temporary container using the exported certificate. The systemd
service ran once successfully on `db_lab2`. The timed drill by Kayden is not done.

**Security sweep (NFR-19, NFR-20).**

| Check | Result |
| --- | --- |
| Each `.env` value against tracked and untracked files and all Git history | None found |
| Pattern scan for literal passwords, keys and tokens | One false positive (a timestamp named `_TOKEN`) |
| `manage.py check --deploy` (local settings) | Warnings for HTTPS settings that local settings turn off, and `axes.W006` |
| `csrf_exempt` use | Report views only; `csrf_protect` is applied after the role check |
| Dynamic SQL in `database/*.sql` (`EXEC(@`, `sp_executesql`) | None found |
| SQL Server accepts a connection with encryption optional | **Yes. NFR-09 not met** |
| Database encrypted at rest | **No. NFR-08 not met for the database** |
| Dependency vulnerability scan | **Not run** |
| Independent review of this diff | **Not run** |

Open: the two NFR gaps above. Neither is exposed beyond loopback.

### Dec 9, 2026 · Form saves in a real browser (F1)

Claude drove the T3 preview browser (Chromium) against `localhost:8001` on `db_lab2_test` at `fcd8345`, with
throwaway accounts that are now disabled. Forms were filled and submitted by script. **This is not hand
acceptance, and it did not use `db_lab2` or Firefox.**

| Layout | Saved | Ledger row |
| --- | --- | --- |
| Registration | New invented patient | Create Patient |
| Check-in | Contact, then check-in | Update Patient, Create Encounter |
| Rooming | Intake | Update Encounter |
| Chart | Visit note draft | Create EncounterNote |
| Shared staff layout | Practice settings | Update PracticeSetting |
| Reports | Visit volume, then a patient export | ReportRun RPT-5, Export RPT-9 |
| Staff administration | New account | AccountCreated |
| Session lock | Unlock, with a 15-second idle timeout | SignIn SessionUnlock |

No CSRF refusal. The Front Desk date-of-birth correction was not saved. The `staff_home` fallback page has
only a sign-out form and no seeded role reaches it.

### Acceptance by hand

| # | Account | Date | Result | Notes |
| --- | --- | --- | --- | --- |
| 1 | `rfontaine` | | | |
| 2 | `tsalas` | | | |
| 3 | `jbeck` | | | |
| 4 | `mwhitcomb` (visit) | | | |
| 5 | `mwhitcomb` (amendment, reports) | | | |
| 6 | `sivers` | | | |
| 7 | `lmercer` | | | |
| 8 | `itcontract` | | | |
| 9 | any (idle lock) | | | |

### Dec 11, 2026 · Dependency vulnerability scan (NFR-20)

`pip-audit -r app/requirements.txt --no-deps` (pip-audit, run from a scratch virtual environment on macOS) against
the 30 pinned packages at `9cb803d`: **no known vulnerabilities found**. It checks pinned versions against
published advisories, so it covers known issues on the scan date only. It does not scan the SQL Server image,
the Azure platform or the operating system. The earlier "Not run" row for this check is superseded.

### Dec 12, 2026 · Azure request timing (live site, F1 and free SQL)

Signed in on https://db-lab-2-demo-2b666b.azurewebsites.net and clicked through search, chart and report
pages twice, with the timing log on (`DJANGO_REQUEST_TIMING`). Read from the App Service log; counts and
milliseconds only. Not a controlled benchmark: one person, one session, different pages in each run.

| Run | Settings | Pages that opened new connections | Slowest page | Typical page |
| --- | --- | --- | --- | --- |
| Before | `CONN_MAX_AGE` 60, 2 workers | 6 of 24 requests, 10 new connections | 2.6 s | warm median 0.59 s (0.42 to 1.1 s); pages that opened a connection 1.2 to 2.6 s |
| After | `CONN_MAX_AGE` 600, 1 worker | 2 of 36 requests, 3 new connections | 2.05 s (the sign-in redirect), then 1.5 s | median 0.76 s, p90 1.04 s (29 pages) |

The second run clicked through heavier pages (visits, medications, allergies, problems, rooming), so its median
is higher than the first run's warm median even though no page was slow. The gain is the missing spikes.

- CPU was 8 to 20 ms on a warm page, so the free CPU quota is not the limit (about 50 CPU seconds used that day
  against 3,600).
- SQL statements took 30 to 60 ms each. The database showed 0 to 1% CPU.
- Opening a connection cost about 0.5 to 1.2 s. The app and database are in different regions (East US 2 and
  Central US); moving the app was tried and refused by quota and region policy.
- **Not run:** the SQL and web suites on this change (they need the Fedora/Podman database), a timing run with
  several users at once (one worker serves one request at a time), and a check that the database still pauses
  after an idle hour. The last two stay open.
