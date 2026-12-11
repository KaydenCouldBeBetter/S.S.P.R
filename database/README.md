# Database scripts

**Status:** built and tested through Sprint 2. Requirements approval was recorded Dec 6. Synthetic data only.

## Build

```bash
./scripts/setup_local.sh                        # build or update db_lab2
./scripts/setup_local.sh db_lab2_test           # build or update the test database, then run tests
./scripts/setup_local.sh db_lab2_test --reset   # drop db_lab2_test first
```

Tests write permanent audit rows, so they run only in `db_lab2_test`. Every script is safe to run again,
but `IF OBJECT_ID` guards don't change an existing table: after editing a table, rebuild the database.

## Run order

| Step | Runs as | What | Azure |
|---|---|---|---|
| `00_server_local.sql`, `01_database.sql` | server admin | Allow contained users; create the database | Skipped: the database is created with the Azure CLI |
| `02_schemas.sql`, `03_principals.sql` | server admin | Schemas, seven roles, contained users | Same |
| `04_tde_certificate.sql`, `05_tde_database.sql` | server admin, through `scripts/enable_tde.sh` only | TDE certificate in master; database encryption key; encryption on (NFR-08) | Skipped: Azure encrypts with a service-managed key |
| `manage.py migrate`, `manage.py seed_staff` | `deploy` | Django tables in `web`; synthetic staff | Same |
| `10`–`13` | `deploy` | Reference, clinical, audit and settings tables | Same |
| `14_clinical_vitals_detail.sql` | `deploy` | Respiratory rate, pain, position and note on `clinical.Vitals`; guarded, so it updates existing databases | Same |
| `20_views.sql` | `deploy` | Internal views | Same |
| `30`–`34` | `deploy` | Security, patient, encounter, clinical and practice settings procedures (40 in `api`) | Same |
| `35_api_amend_worklist.sql` | `deploy` | Amendment record and list, and Today worklist procedures | Same |
| `36_api_intake_flags.sql` | `deploy` | Encounter intake and reconciliation flag procedures | Same |
| `40_rpt_reports.sql` | `deploy` | RPT-1 to RPT-9 (`rpt`) | Same |
| `50_grants.sql` | `deploy` | The access matrix: `EXECUTE` grants per role | Same |
| `51_grants_intake_flags.sql` | `deploy` | Role-scoped intake and flag `EXECUTE` grants | Same |
| `52_grants_amend_worklist.sql` | `deploy` | Role-scoped amendment and worklist `EXECUTE` grants | Same |
| `60_seed_reference.sql` | `deploy` | Diagnosis codes, payers, practice settings | Same |
| `61_seed_synthetic.sql` | `deploy` | 1,000 invented patients, 5,000 encounters; generated | Optional |
| `tests/t10`–`t40` | server admin | Permissions, integrity, security pattern, history, seed | Local only |
| `app/tests/check_*.py` | real runtime users, with deploy reads for fixtures and evidence | Sign-in, MFA-gated patient search, every `api` procedure, timings | Local only |

The exit test is `./scripts/verify_empty_server.sh`; results are in `docs/test-log.md`.

`check_patient_search.py` exercises the staff landing and a CSRF-protected search
through real MFA sessions. It verifies the rendered response and the committed
ledger event on `db_lab2_test`. Enke might ask why the test runs with two
roles. Front Desk proves an allowed search, and Practice Manager proves that an
authenticated user can still be refused and audited.

## Encryption in transit and at rest (NFR-09, NFR-08)

Procedure, trust choice and rollback: [security plan, section 5](../docs/security-recovery-plan.md).

**`server/mssql.conf`** is mounted read-only into the container. It forces encryption on every
connection and allows only TLS 1.2 and 1.3. A mounted file, rather than `mssql-conf set` inside the
container, keeps the setting in Git, applies it to a new empty server on its first start, and leaves
the container no way to change it. `scripts/verify_empty_server.sh` mounts the same file.
**Enke might ask:** if the client doesn't check the certificate, what does this stop? Passive
capture of the traffic. It doesn't stop someone who can impersonate the server, but on 127.0.0.1 that
person already controls the computer.

**`app/tests/check_transport_encryption.py`** proves the setting from outside. It speaks raw TDS: a
pre-login that says "I can't encrypt", then a plain-text sign-in with a made-up account. A server that
forces encryption answers ENCRYPT_REQ and drops the sign-in unread. It also checks that a driver asking
for `Encrypt=no` gets an encrypted session anyway, and that every Django database alias sets
`Encrypt=yes`. Against a container without `mssql.conf`, the first four checks fail.
**Enke might ask:** why not just connect with `Encrypt=no`? Because a server that forces encryption
encrypts that session anyway, so the connection succeeds. Only a client that can't encrypt shows the
refusal.

**`scripts/enable_tde.sh`, `04_tde_certificate.sql`, `05_tde_database.sql`** turn on transparent data
encryption for one lab database. The certificate is exported before any data is encrypted with it, and
`05` refuses unless the server's certificate has the thumbprint of the exported file. The shared
certificate steps are in `scripts/keys.sh`, which `restore_drill.sh` also uses. A restore on a new
server loads both the backup and the TDE certificate.
**Enke might ask:** the backups were already encrypted, so what does TDE add? It protects the live
data and log files and the container volume. And a backup now needs two certificates to open: one for
the backup file and one for the pages inside it.

**`scripts/check_tde_keys.sh`** tests the key handling on its own throwaway server
(`db-lab-2-keytest-<pid>`, port 1435), with temporary key folders and a temporary copy of `.env` whose
key passwords contain `'`, `"`, `$`, `$(`, `\` and spaces. It removes all of them when it ends. It
covers 19 cases:

- a new export stops before encrypting;
- a damaged key, a key under another password, half a pair, or a folder in place of a key file is
  refused without changing anything;
- a folder that appears just before publishing is not nested into;
- the certificate used is the one checked, even if the live `.cer` is swapped afterwards (through
  `KEYS_TEST_HOOK`, which only this script sets);
- wrong existing keys are refused, and `bash -x` prints no password;
- restores import only what they need, make the imported files private, and remove only their own copies.

Against `311895d` with a normal `.env`, 6 cases fail. With these passwords, its first step fails.

**Enke might ask:** why load the private key into `tempdb` instead of checking the file? Only SQL
Server can show that the `.pvk` opens with the password in `.env` and belongs to that certificate. The
check signs a value with the loaded key and verifies it, then drops the copy.

## MFA encryption cutover

1. Put the app in maintenance and stop all workers and jobs that can write the staff authentication tables. Drain in-flight requests before migrating. An old worker can write a plaintext factor that the new app cannot read.
2. Take a verified, protected pre-cutover backup, or record a restorable Azure SQL point in time. Keep access to the existing deployment and serving credentials in the secret store. Use the same `DJANGO_SECRET_KEY` for the migration and the new app. Retain it for recovery and schedule any rotation separately.
3. Run `manage.py migrate --database=deploy` with `config.settings.migration_local` for the local container or `config.settings.migration` for certificate-verified SQL Server. Migration `accounts.0002_encrypt_mfa_secrets` encrypts the existing TOTP and recovery material and preserves recovery-code usage. Keep the database offline to old writers during this step.
4. Start only the new app and verify an existing synthetic staff account can sign in with its existing password and authenticator. On a disposable copy, also verify an unused recovery code works and is consumed once. Existing browser sessions will require sign-in again. Resume traffic after these checks.

If validation fails before traffic resumes, keep maintenance active. Correct the migration or the key configuration and verify again. If rollback is needed, restore the pre-cutover database to a separate target, verify the old app and existing staff credentials against it, then switch traffic back. The encryption migration has no reverse operation. Once traffic resumes, coordinate recovery before any restore so newer database writes and audit rows can be retained.

Run `python app/tests/auth_audit_test.py` from the repository root for the isolated SQLite authentication transaction tests. These inject audit write failures through the normal allauth URLs. The disposable SQL suites still verify the real driver and ledger.

### Staff password lockout (US-04)

Five failed password sign-ins for a staff username within a rolling 15-minute
window lock that account for 15 minutes, regardless of the peer address.
Requests during lockout do not extend it. The Django migration creates a
window in `web.accounts_stafflockoutwindow` so application workers share the count.
Existing Axes counters do not carry over because they lack individual failure
times and were keyed by username and address. Axes still handles the lockout
response and audit signals. Allauth still throttles MFA challenges separately
using the default per-process cache. Reset a lockout by username with
`manage.py axes_reset_username`. An address-only reset does not clear an
account-wide lock. The staff-admin unlock screen and its audit remain open.

**Enke might ask:** Why store individual timestamps? The most recent failure's
timestamp alone cannot tell which earlier failures are still inside the window.

### First sign-in password change

A staff account created with `MustChangePassword = 1` can open only the allauth
change-password page and sign out until the temporary password is replaced. A new
account then enrolls MFA before any clinical page. An enrolled account still passes
MFA at sign-in before it reaches the change page. The new Django hash, the cleared
flag and an `AccountChanged` event with object type `StaffPassword` and the account's ID commit in one
transaction. The session key rotates only after that commit, and other sessions for
the account end. Every staff password change uses the same audited view. Run
`python app/tests/first_signin_password_test.py` for the isolated SQLite checks.
The 24-hour temporary-password expiry from the Wave A design is not enforced yet.

**Enke might ask:** What if the audit write fails? The transaction rolls back, so the
temporary password and the flag stay in place and the page returns a generic error.

## Notes to explain

### `00`–`03`: server, database, schemas, users
Creates a partially contained database, eight schemas owned by `dbo`, one database role per clinical role,
and contained users whose passwords come from `.env`.
**Why:** contained users work the same locally and on Azure. Common ownership lets procedures read tables
that callers can't (ownership chaining).
**Enke might ask:** "Why does `deploy` have a default schema of `web`?" So Django's tables land in `web`. The
admin login maps to `dbo`, whose default schema can't be changed.

### `app/accounts`: the staff account model
Django's user model with the email column removed, a role, and disable fields.
**Why:** no story needs email. Removing it needs a small custom manager, because Django's stock manager
always passes one.
**Enke might ask:** "How is a password stored?" As a salted PBKDF2 hash made by Django; never as plaintext.

### `10`–`11`: reference and clinical tables
Thirteen clinical tables. Eleven tables across the database are temporal, so the engine keeps every past
version. Wrong entries are marked, not deleted. Constraints reject impossible data even if the app misses it.
**Why temporal over triggers:** no trigger code to write and keep in step with each new column.
**Why `RowVer`:** if two people edit one record, the second save is refused instead of silently winning.
**Enke might ask:** "Temporal tables record when. How do you know who?" Each versioned row carries
`ModifiedByStaffUserId` and `ChangeReason`, so every past version keeps its own.

### `12`: audit tables
Two append-only ledger tables. `UPDATE` and `DELETE` fail even for `dbo`.
**Why no foreign keys:** writing an audit row must never depend on another table's state.
**Enke might ask:** "Could a DBA erase a log entry?" Not with `UPDATE` or `DELETE`. Dropping or tampering at a
lower level is what ledger verification and a separate server audit are for.

### `20`: internal views
One definition each of "active medication", "valid vitals" and so on.
**Why:** a procedure can't forget to exclude entries in error.
**Enke might ask:** "Can a user query these views?" No. Nobody is granted anything on them.

### `30`: the shared security pattern and break-glass
Every procedure first checks the caller, then writes its audit row and reads or changes data in one
transaction. Refusals are logged outside that transaction. Reads are held in temp tables and sent only after
`COMMIT`.
**Why:** a caller can't erase a log entry by rolling back, using `INSERT ... EXEC`, switching on implicit
transactions, or cancelling a read halfway. Search results and new entries are logged just after the step that
produces the count or ID, still inside the same transaction.
**Enke might ask:** "Your app passes the user's ID. What stops it lying?" The ID's role must match the database
user making the call (`IS_ROLEMEMBER`), so a Front Desk connection can't act as a nurse. A compromised app
that holds every connection password could still impersonate a user within a role.

### `31`–`33`: patient, encounter and clinical procedures
**Why procedures:** runtime users can't touch tables, and the app can't forget to log. Lists and history are
read through the same rules as everything else.
**Stale saves:** an update passes the `RowVer` it read; if the row changed, error 50004.
**Entries in error:** marked with a reason, shown under "Corrections", left out of current views.
**Enke might ask:** "Two people edit one medication. What happens?" The first save wins; the second is refused
and must reload, so nothing is overwritten unseen.

### `40`: reports
Same caller check and audit pattern as `api`. A run is logged with its non-identifying filters; viewing or
exporting one patient's record (RPT-6, RPT-9) also names the patient. List reports (RPT-1 to RPT-4) don't log
each patient shown, so RPT-6 won't mention them.

| Report | Rule chosen here |
|---|---|
| RPT-2 | "Above goal" means systolic or diastolic strictly greater than the goal |
| RPT-3 | Insurance is the plan in effect on the visit date; `@ForExport = 1` (the CSV) is audited as `Export` |
| RPT-5 | A visit is "new" when the patient has no earlier one |
| RPT-7 | After hours means outside office hours, or a weekend |
| RPT-8 | Includes access denials; the System Admin sees no patient identifiers |
| RPT-9 | Includes entries in error with their status; no insurance |

### `50`: grants
One block per role. A role can do exactly what is listed and nothing else.
**Enke might ask:** "How would you prove the System Admin can't read charts?" The role has no `EXECUTE` grant on
any `api` procedure and no table permission.

### `app/tests/check_api.py`
Signs in as each real runtime user, calls all 49 procedures, and checks results, refusals and audit rows.
It fails if a new procedure isn't exercised.
**Enke might ask:** "How do you know every access is logged?" Every successful call in this test must leave an
audit row.

### Rules the procedures enforce beyond the design (changeable)

| Rule | Procedure |
|---|---|
| A search needs two letters of the last name, a birth date or a phone number; at most 50 results | `usp_Patient_Search`, `_Lookup` |
| "Similar" patient: same birth date and similar last name (`SOUNDEX` or first three letters), or same phone | `usp_Patient_Register` |
| Front Desk's contact update can also correct names | `usp_Patient_UpdateContact` |
| One open encounter per patient per practice day | `usp_Encounter_CheckIn` |
| Only a provider sets "in progress"; nurses and MAs can mark roomed or cancel | `usp_Encounter_SetStatus` |
| No new or corrected vitals after signing; marking an error is still allowed | `usp_Vitals_Save`, `_MarkError` |
| Signing needs note text and the version that was read | `usp_Encounter_Sign` |
| The break-glass chart has no insurance; its reason stays in the break-glass table | `usp_BreakGlass_*` |
| The duplicate-override reason goes into audit `Detail`, as the design says | `usp_Patient_Register` |

### `tests/t10`: the permission matrix
Holds its own copy of the access matrix, compares it with every permission in the database, then calls all 49
procedures as each of the seven role users and `web_app`.
**Why two methods:** the catalog comparison finds extra grants; calling finds a grant that disagrees with a
procedure's own role list.
**Enke might ask:** "How do you know Front Desk can't see clinical data?" Every clinical procedure raises
permission error 229 for `rt_frontdesk`, and it has no table access.

### `60`–`61` and `scripts/gen_synthetic.py`: seed data
Reference lists, then invented patients and visits from a fixed seed, so every build has the same data.
Phones use 555-0100 to 555-0199 and postal codes are unassigned.
**Limits:** rows are loaded directly, so they have no audit entries, and history timestamps are the load time.
**Enke might ask:** "Is any of this real?" No. It's generated, and the contact details can't reach anyone.

### `scripts/verify_empty_server.sh`
Runs the build twice on a temporary server that starts with nothing.
**Why:** a build that works only on a machine already set up doesn't prove US-29.
**Enke might ask:** "Can you rebuild this for another practice?" Yes: one script, under a minute here.

### `scripts/setup_local.sh`
Rebuilds in the required order and, on the test database, runs the tests and stops on any `FAIL`.
**Why:** one command proves the database can be rebuilt (US-29).
**Enke might ask:** "What stops `--reset` from wiping real work?" The script accepts it only for `db_lab2_test`.

## Rules from the spike

- Wait with `wait_for_sql` (`scripts/lib.sh`): `master` accepts sign-ins before other databases are open.
- `api` procedures raise if `@@TRANCOUNT > 0`, so a denial audit row can't be rolled back by a caller.
- Django's `accounts` app sets `default_auto_field = AutoField`, so `web.StaffUser.id` is `int`.

### `35` and `52` · Amendments and Today

US-21 appends a final amendment decision and audits its generated ID. US-27
returns the practice date and a queue projection after the count-only audit
commits. The grant file limits both contracts to their role matrix.
`tests/t10_permissions.sql` checks the grants and execution. The setup suite
runs `app/tests/check_amendments_worklist.py` through `check_api.py`,
covering denied roles, input validation, original note history and queue
scope. See [the contracts and role walkthrough](../docs/amendments-worklist.md).

### Encounter intake and reconciliation flags

`36_api_intake_flags.sql` and `51_grants_intake_flags.sql` add the US-12 and
US-13 procedures and role grants. Intake uses the encounter's temporal period
start for stale checks. Flags have an independent, audited create and resolve
lifecycle. See [the contract and manual walkthrough](../docs/intake-flags.md).
The disposable suite exercises both contracts in `t10_permissions.sql`,
`t31_intake_flags.sql` and `app/tests/check_api.py`. Run
`app/tests/check_vitals.py` with the validation settings and disposable
database for the MFA-gated Django workflow.
