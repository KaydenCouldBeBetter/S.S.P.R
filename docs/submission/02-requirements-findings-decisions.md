# 2. Requirements, Findings and Decisions

DB Lab 2: Secure Patient Records System for Primary Care  
Kayden Streiff · CISY 8503 · Prof. Evan Enke · December 11, 2026

This document lists what the system had to do, what I decided along the way and why, what the reviews found,
and what is still open. The data is synthetic and the system is designed to support HIPAA Security Rule
safeguards; it is not certified.

## 2.1 Requirements at a glance

The requirements specification (v1, December 2) holds 30 user stories, 20 non-functional requirements (NFRs),
a role-to-data access matrix and nine reports. Every story traces to a HIPAA provision and to the success
criterion that verifies it ([document 1, section 1.7](01-needs-assessment.md#17-success-criteria)).

| Group | Stories | Priority mix |
|---|---|---|
| Accounts and sign-in | US-01 to US-06 | 5 Must, 1 Should |
| Registration and check-in | US-07 to US-10 | 4 Must |
| Rooming and the visit | US-11 to US-21 | 7 Must, 4 Should |
| Reports and records requests | US-22 to US-27 | 5 Must, 1 Could |
| Operations and recovery | US-28 to US-30 | 2 Must, 1 Could |

### Where each story is built

All 30 stories have a page, a script or both. Each feature document records the roles, the procedures and
their result sets, the expected denials, the audit behavior and the acceptance checks.

| Stories | What was built | Feature document in `docs/` |
|---|---|---|
| US-01, 02, 04, 05 | Staff accounts, disable, unlock, one-time password handoff | `staff-admin.md`, `password-reset.md` |
| US-03, 06 | Password, authenticator code, recovery codes, idle lock, 12-hour limit | `session-lock.md`, `staff-home.md` |
| US-07, 08 | Patient search and registration with duplicate warning | `registration.md` |
| US-09, 10 | Contact and insurance updates, check-in, corrections | `front-desk-service.md`, `front-desk-corrections.md` |
| US-11 | Rooming vitals with range checks and entry in error | `vitals.md`, `visit-reason-vitals-detail.md` |
| US-12, 13 | Intake answers and reconciliation flags | `intake-flags.md` |
| US-14, 15, 18 | Medication and allergy reconciliation with dose history | `clinical-lists.md` |
| US-16 | One-screen chart summary | `chart.md` |
| US-17, 19 | Visit notes, signing, take-over, problem list | `visit-note.md`, `problems.md` |
| US-20 | Break-glass access page and review | `break-glass.md` |
| US-21, 27 | Amendments and the Today worklist | `amendments-worklist.md` |
| US-22 to 26 | Nine report pages (RPT-1 to RPT-9) | `reports.md`, `reports-admin-ui.md` |
| US-28 | Scheduled encrypted backups and point-in-time restore | `security-recovery-plan.md`, `demo-drill.md` |
| US-29 | Numbered, re-runnable setup scripts | `database/README.md` |
| US-30 | Practice settings with history | `practice-settings.md` |

### Non-functional requirements

| ID | Requirement | Where it stands |
|---|---|---|
| NFR-01 | One account per person | Met. Tested in the staff and sign-in suites |
| NFR-02 | 12-character passwords, authenticator code, no forced rotation | Met in the sign-in flow |
| NFR-03 | Lockout after 5 failures in 15 minutes | Met (django-axes, by username) |
| NFR-04 | 15-minute idle limit | Met with limits: hiding an open page needs JavaScript; the server refuses the next request either way ([session lock](../session-lock.md)) |
| NFR-05 | Server-side authorization on every request | Met in views and in database grants |
| NFR-06 | Audit every sign-in, view, change, report, export and break-glass use | Met; one audit row per action tested |
| NFR-07 | Keep audit rows 6 years | Met by construction: no role can delete audit rows |
| NFR-08 | Encryption at rest | Backups encrypted. Azure SQL encrypts at rest by default. **Local `db_lab2` TDE built and tested but not yet turned on** |
| NFR-09 | TLS 1.2 or later | SQL Server forces TLS locally and on Azure. HTTPS-only on Azure. **Local web traffic is plain HTTP on loopback** |
| NFR-10 | No hard deletes; history kept | Met. Tested |
| NFR-11 | Role-to-data matrix enforced | Met. Every role and procedure cell tested by execution |
| NFR-12 | No patient data in URLs, logs or error pages | Met by design (opaque handles, no search terms logged); no independent log review |
| NFR-13 | Backups apart from the live database; RPO 1 hour, RTO 4 hours | Scheduled every 30 minutes; restore tested. **No off-computer copy; timed drill by me not done** |
| NFR-14 | Written emergency-mode and emergency-access procedure | Written, in the security plan |
| NFR-15 | Check-in and vitals under 1 minute | **Timed walkthroughs not done** |
| NFR-16 | Search and summary under 2 seconds; reports under 5 seconds | Met at the database call: slowest report 123 ms, slowest summary 51 ms |
| NFR-17 | New practice database in under 30 minutes | Met: the empty-server build runs in under 2 minutes |
| NFR-18 | Record export under 1 minute | Met: slowest export 8 ms at the database call |
| NFR-19 | No secrets in source | Scan found none (Dec 9). Re-scan before submitting |
| NFR-20 | Security sweep with no open high findings | Sweep recorded Dec 9; dependency scan run Dec 11 with no known vulnerabilities; **independent review not run** |

## 2.2 Role access

Each role reaches only the data its job needs (minimum necessary, 45 CFR 164.502(b) and 164.514(d)). The
matrix below is the requirement. The database enforces it with grants, and a test executes every cell.

| Data area | Provider | Nurse | Med. Asst. | Front Desk | Billing | Practice Mgr | System Admin |
|---|---|---|---|---|---|---|---|
| Accounts and roles | none | none | none | none | none | read | create, read, update, disable |
| Demographics | read | read | read | create, read, update | read | read (name, DOB) | none |
| Insurance | none | none | none | create, read, update | read | none | none |
| Vitals and intake | read | create, read, update | create, read, update | none | none | none | none |
| Visit note and plan | create, read, update | read | summary only | none | none | none | none |
| Diagnosis codes | create, read, update | read | none | none | read | report only | none |
| Medications and allergies | create, read, update | create, read, update | read, flag | none | none | none | none |
| Problem list | create, read, update | read | read | none | none | none | none |
| Amendments | create, read | read | none | none | none | read | none |
| Patient record export | create | none | none | none | none | create | none |
| Audit log | none | none | none | none | none | read | sign-in and account events only |
| Practice settings | none | none | none | none | none | create, read, update | none (see 2.3) |

**Break-glass:** a Nurse or Medical Assistant can read one chart at Provider level after typing a reason of at
least 10 characters. Access ends after 4 hours or at sign-out, and every use shows on the Practice Manager's
reports.

### Reports

| ID | Report | Who may run it |
|---|---|---|
| RPT-1 | Follow-up due | Provider, Nurse |
| RPT-2 | Blood pressure above goal | Provider, Nurse |
| RPT-3 | Daily encounters for billing (page and audited CSV) | Billing |
| RPT-4 | Signed encounters missing codes | Billing, Provider |
| RPT-5 | Visit volume (table and chart, no patient identifiers) | Practice Manager |
| RPT-6 | Access log by patient | Practice Manager |
| RPT-7 | Access log by user, with after-hours flag | Practice Manager |
| RPT-8 | Security events | Practice Manager, System Admin |
| RPT-9 | Patient record export (printable page, audited) | Provider, Practice Manager |

## 2.3 Decision log

| Date | Decision | Options considered | Reason | Decided by |
|---|---|---|---|---|
| Dec 2 | Django on SQL Server; Azure SQL free offer and App Service, local Podman fallback ([ADR 0001](../adr/0001-stack.md)) | Other web stacks, other databases | Lab requires SQL Server; Django supplies sign-in, MFA and lockout libraries; free hosting | Kayden |
| Dec 2 | D1: temporal tables for history | Ledger tables; trigger-filled history tables | One-line history queries; the engine does the copying so the app can't skip it | Kayden |
| Dec 2 | D2: seven runtime database users, one per role, `EXECUTE` only | One user with a permission table; Django checks only | The matrix lives in grants the engine enforces and a script can test | Kayden |
| Dec 2 | D3: accounts in a Django-managed table | A T-SQL table mapped to an unmanaged model | The sign-in libraries expect a Django user model | Kayden |
| Dec 2 | D4: collect only name, birth date, sex, address, phone, insurance member ID | Also email and SSN | Minimum necessary; no story needs them | Kayden |
| Dec 2 | D5 to D10: no email column; entries in error instead of deletes; only Front Desk opens an encounter; assigned provider signs; rowversion stops stale saves; Sprint 1 scope | | Least data, no deletes, no lost updates | Kayden |
| Dec 6 | Requirements approval recorded (**confirm**: the status log records Prof. Enke's approval on this date) | | Gate before the web build | Prof. Enke, as relayed by Kayden |
| Dec 6 | Session lock: password only after 15 idle minutes inside a 12-hour session; no trust-browser cookie | NIST re-authentication against a trust cookie | Keeps re-sign-in fast without weakening MFA | Kayden |
| Dec 6 | Lost phone: recovery code, else System Admin resets the authenticator, audited | | A way back in that leaves a record | Kayden |
| Dec 6 | Temporary passwords: generated, shown once, expire in 24 hours, changed at first use | | The admin never learns a lasting password (US-05) | Kayden |
| Dec 6 | Home page by role: Front Desk to search, MA, Nurse and Provider to Today, Billing and Practice Manager to Reports, System Admin to Accounts | | Land each role on its main task | Kayden |
| Dec 6 | System Admin gets custom account pages, not Django admin | | Django admin would show more than the role may see | Kayden |
| Dec 6 | Chart and report links use opaque per-session handles | | Keeps patient identifiers out of URLs | Kayden |
| Dec 6 | Only RPT-3 (CSV) and RPT-9 (printable page) produce downloads; both are audited as Export | | Every copy leaving the system is on the record | Kayden |
| Dec 6 | Practice name is a separate setting from the "DB Lab 2" app name | | | Kayden |
| Dec 9 | ADR 0001 accepted | | | Kayden |
| Dec 9 | Block Front Desk cancel after intake; build scheduled encrypted backups; leave US-05 and US-20 for later | | Protect clinical entries; close the recovery gap | Kayden |
| Dec 11 | Off-computer backup copy accepted as a known limit for this lab | A second location | No budget or second host | Kayden |
| Dec 11 | System Admin cannot read practice settings (the v1 matrix allowed read) **[confirm]** | | Recorded in the docs as a deliberate denial | Kayden |

## 2.4 Review findings

On December 9 I reviewed the build and wrote the findings down as a handbook
([findings-2026-12-09.md](../findings-2026-12-09.md), kept as a dated record). The table shows where each one
ended.

| ID | Finding | Resolution |
|---|---|---|
| F1 | Every form failed in a real browser with "403 CSRF verification failed" | The page header sent `no-referrer`, so browsers posted `Origin: null`. Changed to `same-origin`. A test now fails if a page with a form uses `no-referrer`. Forms on every layout saved in a browser check on Dec 9 |
| F2 | No story accepted by hand | **Open.** Nine role checks are listed in the test log with blank results |
| F3 | Backups and restore incomplete | Built: systemd timer every 30 minutes, AES-256 encryption, `RESTORE VERIFYONLY` after each run, point-in-time restore script. Off-computer copy is a stated gap |
| F4 | Restore drill part done | Restore tested on a test database and on an empty server. **The timed drill by me is not done** |
| F5 | Required documents missing | Written: security plan, user guides, self-evaluation, demo script, architecture, data dictionary, ERD; ADR accepted. This package adds the compiled set |
| F6 | Security sweep not recorded | Recorded Dec 9. Found: SQL Server accepted unencrypted connections, database not encrypted at rest, no dependency scan. First fixed (forced TLS); second built, not yet on locally; third run Dec 11 with no known vulnerabilities |
| F7 to F11 | Unstyled pages, missing sign-out, unstyled sign-in pages, a Change Email link for accounts that have no email | Fixed in the shared layout and sign-in templates. The interface redesign merged Dec 11 |
| Not built | US-05 password reset; US-20 break-glass page; Azure deployment | All three built afterwards |

Review rounds during the build found and fixed more (see the [test log](../test-log.md)). Two examples:

- Audit rows for new medications, allergies, problems, vitals and insurance did not record the new entry's ID.
  All tests passed at the time. I found it by rereading the procedure and added a test.
- With implicit transactions on, a caller's rollback could have erased audit rows. Every procedure now turns
  the setting off, tested through a real sign-in.

## 2.5 Open items

I am listing these as open on purpose. A result field left blank means I have not done the check.

| Item | Why it matters | Owner | Result |
|---|---|---|---|
| Hand acceptance by role (9 checks: `rfontaine`, `tsalas`, `jbeck`, `mwhitcomb` twice, `sivers`, `lmercer`, `itcontract`, idle lock) | Automated checks passed while forms failed in a browser | Kayden | |
| Demonstration and final approval from Prof. Enke | Checklist item 8 | Kayden | |
| Timed walkthroughs: check-in edit and vitals entry under 1 minute (NFR-15) | Usability criterion | Kayden | |
| Timed restore drill on `db_lab2` (NFR-13) | Only the scripted restore on test databases is recorded | Kayden | |
| Dependency vulnerability scan (NFR-20) | Run Dec 11: no known vulnerabilities in the 30 pinned packages ([test log](../test-log.md)) | Done | Pass |
| Independent review of the final diff | Not run | | |
| TDE turned on for local `db_lab2` (NFR-08) | Built and tested; two-pass script needs the key copied off the computer first | Kayden | |
| Off-computer copy of backups, keys and `.env` | One computer holds everything | Accepted as a known limit (Dec 11) | |
| Full SQL and web suites on Azure; screens past MFA enrollment | They write permanent rows and need the `sa` role | Kayden, by hand | |
| Test run on the exact submitted commit | The last full recorded run is Dec 9 and 10; changes since then are covered by the focused runs in the test log | Kayden | |

## 2.6 Traceability

The full story-by-story matrix (priority, NFRs, HIPAA citation, evidence, success criterion) is in the
requirements specification v1. The matrix is not repeated here. Test coverage by story is in
[document 5, section 5.3](05-security-and-test-evidence.md#53-test-evidence).
