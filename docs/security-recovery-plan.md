# Security and data recovery plan

Written Dec 9, 2026 and updated through Dec 11. The system is designed to support HIPAA Security Rule
safeguards. All data is synthetic. The reference practice, Hollow Pine Family Medicine, is fictional.

## 1. What is protected

| Asset | Where | Holds patient data |
|---|---|---|
| Database `db_lab2` (clinical, history, audit) | SQL Server 2025 container, local volume; TDE once `enable_tde.sh` has run (section 5) | Yes |
| Django sessions and staff accounts | `web` schema in the same database | Session data is encrypted, but session keys are stored in plain text (section 2); accounts are staff data |
| Backups | `~/db-lab-2-backups`, AES-256 encrypted | Yes |
| Backup and TDE certificates, and `.env` | `~/db-lab-2-keys`, repository folder (not in Git) | No, but they open the data |
| Printed records, billing CSV | Wherever staff save them | Yes, and outside the system's control |

Diagram: [architecture and data flow](design/architecture.md).

## 2. Risk register

| Risk | Safeguard in place | What is left |
|---|---|---|
| Guessed or stolen password | 12-character minimum, authenticator code, lockout after 5 failures in 15 minutes | Phishing of a live code |
| Unattended workstation | Lock after 15 minutes idle; new sign-in after 12 hours | The server refuses protected pages after 15 idle minutes, but it can't hide a page already on screen: with JavaScript the page is hidden at the lock; without it the page stays visible until someone navigates or the workstation locks. Typing alone doesn't count as activity. The workstation's screen lock is the backstop ([session lock](session-lock.md)) |
| Session taken over from the database | Session data is encrypted; `web_app` is the only runtime user with grants on `web` (the seven role users have none; `deploy`, which runs migrations, can read it as `db_owner`); the idle lock and 12-hour limit apply | **Known limit:** Django's database session backend stores each session key, which is the cookie value, in plain text in `web.django_session`. Whoever reads it can use a session that isn't locked or expired. The cookie travels over TLS with the non-local settings; local web traffic is plain HTTP |
| Former staff access | Disable ends the session on its next request | Someone has to disable the account |
| Staff snooping | Every chart view and change is audited; access reports by patient and by user | Review is manual; nothing alerts |
| Reaching data outside the role | Server-side role checks; one database user per role with `EXECUTE` only | An attacker who takes the web server holds every role's password |
| SQL injection | Parameterized stored procedures only | New code must keep to this |
| Cross-site request forgery | Django CSRF checks on every form post | None known |
| Changed or deleted audit rows | Append-only ledger tables | No separate server audit; ledger verification is not scheduled |
| Mistake or corruption | Temporal history, no hard deletes, point-in-time restore | Up to 30 minutes between log backups |
| Ransomware or lost computer | Encrypted backups kept outside the database volume | **Backups, keys and `.env` are on the same computer. No off-computer copy.** |
| Disk or database file theft | Backups are encrypted; the database listens on loopback only. TDE is built and tested but not turned on for `db_lab2` | **`db_lab2` data and log files are not TDE-encrypted.** After TDE is on, earlier log records stay readable until overwritten (section 5). The certificates sit on the same computer |
| Network interception | SQL Server forces encryption (TLS 1.2+) and refuses clients that won't encrypt; the app listens on loopback only | **Local web traffic is plain HTTP.** Local database clients don't verify the server's certificate (section 5) |

## 3. Access control and review

- One account per person, one role per account. The access matrix is enforced by database grants and
  tested cell by cell (`database/tests/t10_permissions.sql`).
- The System Admin cannot read patient data.
- The Practice Manager reviews, weekly: **Security events** (failed sign-ins, lockouts, denials, account
  changes), **Access log by user** (after-hours access) and, on any complaint, **Access log by patient**.
- Audit rows and this documentation are kept at least 6 years (NFR-07). Nothing in the system deletes
  audit rows.

## 4. Backup and recovery

**Targets:** lose at most 1 hour of data (RPO); working again within 4 hours (RTO).

| Item | Setting |
|---|---|
| Schedule | systemd user timer, every 30 minutes: first run of each UTC day is a full backup, later runs are log backups |
| Encryption | AES-256 with server certificate `db_lab2_backup_cert`; the pages inside are also TDE-encrypted once TDE is on |
| Keys | `db_lab2_backup_cert` and `db_lab2_tde_cert`, each with its private key, in `~/db-lab-2-keys`; their passwords in `.env` |
| Check | `RESTORE VERIFYONLY` after every backup |
| Retention | Nothing is pruned. A full backup is about 19 MB a day |
| Monitoring | None. Check `journalctl --user -u db-lab-2-backup.service` each working day |

**If deployed to Azure SQL Database:** Azure-managed TDE would cover the database, transaction log
and backups at rest (NFR-08). Verify TDE on both the source and restored database and retain the matching
Django key for MFA and session recovery. NFR-09 would use certificate-verified SQL TLS and App Service
HTTPS-only with Django HSTS and secure cookies. Replace the local backup timer, certificate exports and
disk restore commands with Azure-managed backups and a point-in-time restore into a separate database.
Verify retention and backup redundancy for the selected tier, and time a restore and browser sign-in
against the one-hour RPO and four-hour RTO before relying on this procedure.
See the [Azure deployment plan](azure-deployment-plan.md) and the [as-built record](azure-deployment.md).

### Restore after a mistake

1. Note the time just before the mistake, in UTC.
2. `./scripts/restore_drill.sh log`
3. `./scripts/restore_drill.sh restore "<time>"`. This builds `db_lab2_restore` and leaves `db_lab2` alone.
4. Check the restored copy, then decide whether to copy values back or switch the app to it
   (`DB_NAME=db_lab2_restore`). Switching loses what was entered after the restore point.

### Restore onto a new computer

Needs the backup folder, the key folder and `.env`. Without all three the backups cannot be read, so keep a
copy of the key folder and `.env` somewhere other than the computer they protect. The restore loads the
backup certificate from the key folder, and the TDE certificate only when the chosen backups were taken
with TDE on. If those backups need a TDE certificate the key folder doesn't hold, it stops and names the
missing thumbprint.

1. Install the prerequisites in the [README](../README.md) and copy the three items into place.
2. `./scripts/start_sql.sh`
3. Pick a restore point earlier than the newest log backup's file name (UTC), then run
   `TARGET=db_lab2 ./scripts/restore_drill.sh restore "<time>"`.
4. Start the app, sign in, open a recently seen patient and check the access log.
5. `./scripts/restore_drill.sh schedule`

Tested Dec 9, 2026 on an empty temporary server with test-database backups. Repeated Dec 10 with a
TDE-encrypted test database: point-in-time restore on the same server and on an empty server, which
refused the restore until the TDE certificate was loaded. The timed drill on `db_lab2` by Kayden is in
[the drill](demo-drill.md) and not yet done.

## 5. Encryption in transit and at rest (NFR-09, NFR-08)

### In transit

`database/server/mssql.conf`, mounted read-only into the container by `compose.yaml`, sets
`forceencryption = 1` and `tlsprotocols = 1.2,1.3`. Every connection is encrypted, whatever the client
asks for. A client that can't encrypt is refused at pre-login. `app/tests/check_transport_encryption.py`
checks this in every `setup_local.sh db_lab2_test` run, and checks that each Django database alias sets
`Encrypt=yes`.

**Trust choice.** The server uses the self-signed certificate SQL Server makes at startup. Local clients
(`config.settings.local`, `migration_local`, and `sqlcmd -N -C` in the scripts) set `Encrypt=yes` with
`TrustServerCertificate=yes`: traffic is encrypted, but the client doesn't check who it is talking to. This
is accepted because the port is bound to 127.0.0.1. Anyone who can intercept loopback traffic already
controls the computer and `.env`. The serving and migration settings for Azure (`base`, `migration`)
validate the certificate. Pinning a project certificate (`Encrypt=strict` with `ServerCertificate=`) is
possible later. It needs a certificate file mounted into the container: SQL Server 2025 refuses strict
connections with its self-signed certificate.

### At rest

Transparent data encryption (TDE) encrypts the data and log files, and so every backup, with AES-256.
`./scripts/enable_tde.sh [database]` (default `db_lab2`) does it in this order, and is safe to run again:

1. Adds `DB_TDE_CERT_PASSWORD` to `.env` if missing, and creates master's database master key if missing.
2. `database/04_tde_certificate.sql`: creates `db_lab2_tde_cert` in master. It is separate from the backup
   certificate so either can be replaced alone.
3. Exports the certificate and private key to `~/db-lab-2-keys`, through a staging folder, and publishes
   the pair only when both files are complete. It never overwrites a file, and refuses a folder that
   holds a different certificate of that name, only half a pair, or a folder or link in place of a key
   file. **A run that exports a new pair stops here,** so the copy off the computer happens before
   anything is encrypted.
4. On the next run, copies the exported pair once into a private snapshot and proves that snapshot opens
   with `DB_TDE_CERT_PASSWORD`: it loads the pair into `tempdb` under a throwaway name, signs and
   verifies a value with it, and drops it. The thumbprint used from here on comes from that snapshot.
5. `database/05_tde_database.sql`: refuses unless the server's certificate matches the exported file's
   thumbprint, and refuses a database encryption key that already exists but isn't AES-256 under that
   certificate. Then it creates the key if needed and turns encryption on. The script checks the key
   again before it reports success.
6. Waits until every page is encrypted, then prints the state.

Steps for `db_lab2` (not yet done):

1. `./scripts/restore_drill.sh log`, so there is a restore point from before the change.
2. `./scripts/enable_tde.sh`. It exports the certificate and stops without encrypting.
3. Copy `~/db-lab-2-keys` (now four files) and `.env` off this computer.
4. `./scripts/enable_tde.sh` again. It checks the pair and encrypts.
5. `./scripts/restore_drill.sh full`, the first full backup of the encrypted database.

**Left over.** Log records written before TDE was turned on stay readable in the log file until SQL
Server reuses that part of the log. In testing, normal write activity with log backups overwrote them.
Database pages that were copied, freed or swapped before encryption are not covered. Neither is the
container's memory.

**Limits.**

- Run `enable_tde.sh` with no other administrator connected to the server. The key checks in step 5
  and `ALTER DATABASE ... SET ENCRYPTION ON` are separate statements, and a change made by another
  session between them is not detected. The final check in step 5 would report a key that changed
  before encryption finished, but not every possible change.
- Passwords in `.env` may contain any character. Write them with shell quoting (for example
  `NAME='it'"'"'s'`), because `.env` is read by bash. The scripts double any `'` before a password goes
  into SQL. Tracing (`bash -x`) is switched off inside the scripts, so it never prints a password.
- Every temporary copy of a key or backup inside the container goes in its own folder under
  `/var/opt/mssql/backup`, which is removed when the step ends. If removal fails, the script stops and
  names the folder.

If step 5 refuses an existing key, find out who made it first. Then, inside the database, move it to
the exported certificate with `ALTER DATABASE ENCRYPTION KEY ENCRYPTION BY SERVER CERTIFICATE
db_lab2_tde_cert;`, or replace a weaker key with `ALTER DATABASE ENCRYPTION KEY REGENERATE WITH
ALGORITHM = AES_256;`, and run the script again.

### Rollback

- **Force encryption:** remove the `mssql.conf` line from `compose.yaml` and run `./scripts/start_sql.sh`.
  Clients need no change; they already ask for encryption.
- **TDE:** `ALTER DATABASE [db_lab2] SET ENCRYPTION OFF;`, wait until `sys.dm_database_encryption_keys`
  shows state 1, then `USE db_lab2; DROP DATABASE ENCRYPTION KEY;`. Keep `db_lab2_tde_cert` in master
  and in the key folder for as long as any backup taken while TDE was on is kept: those backups need it.

## 6. Emergency-access procedure (NFR-14, 164.312(a)(2)(ii))

A nurse or medical assistant who urgently needs more of a chart than their role shows uses the emergency
(break-glass) page (US-20, [details](break-glass.md)):

1. Select **Emergency access** in the top bar, find the patient and select **Continue to reason**.
2. Check the name and date of birth, give a reason of at least 10 characters and select
   **Start emergency access**. A read-only view of that patient's chart opens, recorded under your own name.
3. When the emergency ends, select **End emergency access**. If the page says access couldn't be ended,
   select it again. Otherwise access ends after 4 hours, at sign-out, or when you start emergency access
   for another patient.
4. The Practice Manager reviews each use within one business day: **Security events** shows the start and
   reason, and **Who opened a patient's record** also shows each chart view.

**Fallback, only if the emergency page can't be used** (if the application or database is down, see
section 7):

1. Ask any signed-in Provider to open the chart. The view is recorded under the Provider's name.
2. If no Provider is available, ask the Practice Manager to create the printable patient record
   (**Reports**, **Export a patient's record**). The export is recorded with the patient.
3. Write in the emergency-access log (paper, kept by the Practice Manager): date and time, who needed it,
   who opened it, patient MRN, reason.
4. Shred the printout when the emergency ends.
5. The Practice Manager compares the log with the access report within one business day.

Nobody shares a password or uses another person's session, in an emergency or otherwise.

If no account can administer staff, whoever holds `.env` can reset a password from the server with
`manage.py changepassword`. Record who did it and why: this path writes no audit row.

## 7. Emergency-mode operation (164.308(a)(7)(ii)(C))

When the application or database is unavailable:

1. The Practice Manager declares downtime and notes the start time.
2. Front Desk keeps a paper arrival list. Clinicians chart on paper downtime forms: patient name, date of
   birth, vitals, note, orders. Ask patients about allergies and medications directly.
3. Try, in order: restart the app; restart the database (`./scripts/start_sql.sh`); restore (section 4);
   rebuild on another computer.
4. Paper stays in the clinical area and is never photographed or emailed.
5. After recovery, enter the paper records, note "downtime entry" in the change reason, and shred the paper
   once checked.
6. Record the cause, the data lost and the times.

## 8. Incident response

1. **Contain:** disable the account, stop the app, or disconnect the computer.
2. **Preserve:** take a log backup; do not delete anything.
3. **Assess:** run the access and security reports for the period; list the patients involved.
4. **Notify:** the Practice Manager decides on notification under the HIPAA Breach Notification Rule,
   with legal advice.
5. **Recover and review:** restore if needed, rotate the passwords in `.env`, write down what changed.

## 9. Practice responsibilities (not done by software)

Staff training and sanctions, physical and workstation security, malware protection, a signed business
associate agreement with any hosting provider, an off-site copy of backups and keys, and a yearly review of
this plan with one restore test.
