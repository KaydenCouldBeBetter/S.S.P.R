# Security and data recovery plan

Draft, Dec 9, 2026, for Kayden to review. The system is designed to support HIPAA Security Rule
safeguards. All data is synthetic. The reference practice, Hollow Pine Family Medicine, is fictional.

## 1. What is protected

| Asset | Where | Holds patient data |
|---|---|---|
| Database `db_lab2` (clinical, history, audit) | SQL Server 2025 container, local volume | Yes |
| Django sessions and staff accounts | `web` schema in the same database | Sessions are encrypted; accounts are staff data |
| Backups | `~/db-lab-2-backups`, AES-256 encrypted | Yes |
| Backup certificate and `.env` | `~/db-lab-2-keys`, repository folder (not in Git) | No, but they open the data |
| Printed records, billing CSV | Wherever staff save them | Yes, and outside the system's control |

Diagram: [architecture and data flow](design/architecture.md).

## 2. Risk register

| Risk | Safeguard in place | What is left |
|---|---|---|
| Guessed or stolen password | 12-character minimum, authenticator code, lockout after 5 failures in 15 minutes | Phishing of a live code |
| Unattended workstation | Lock after 15 minutes idle; new sign-in after 12 hours | 15 minutes of exposure |
| Former staff access | Disable ends the session on its next request | Someone has to disable the account |
| Staff snooping | Every chart view and change is audited; access reports by patient and by user | Review is manual; nothing alerts |
| Reaching data outside the role | Server-side role checks; one database user per role with `EXECUTE` only | An attacker who takes the web server holds every role's password |
| SQL injection | Parameterized stored procedures only | New code must keep to this |
| Cross-site request forgery | Django CSRF checks on every form post | None known |
| Changed or deleted audit rows | Append-only ledger tables | No separate server audit; ledger verification is not scheduled |
| Mistake or corruption | Temporal history, no hard deletes, point-in-time restore | Up to 30 minutes between log backups |
| Ransomware or lost computer | Encrypted backups kept outside the database volume | **Backups, keys and `.env` are on the same computer. No off-computer copy.** |
| Disk or database file theft | Backups are encrypted; the database listens on loopback only | **Database files are not encrypted at rest** (NFR-08) |
| Network interception | Database connections from the app are encrypted; the app listens on loopback only | **Local web traffic is plain HTTP; SQL Server still accepts unencrypted connections** (NFR-09) |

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
| Encryption | AES-256 with server certificate `db_lab2_backup_cert` |
| Keys | Certificate and private key in `~/db-lab-2-keys`; their passwords in `.env` |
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
See the [Azure deployment plan](azure-deployment-plan.md).

### Restore after a mistake

1. Note the time just before the mistake, in UTC.
2. `./scripts/restore_drill.sh log`
3. `./scripts/restore_drill.sh restore "<time>"`. This builds `db_lab2_restore` and leaves `db_lab2` alone.
4. Check the restored copy, then decide whether to copy values back or switch the app to it
   (`DB_NAME=db_lab2_restore`). Switching loses what was entered after the restore point.

### Restore onto a new computer

Needs the backup folder, the key folder and `.env`. Without all three the backups cannot be read, so keep a
copy of the key folder and `.env` somewhere other than the computer they protect.

1. Install the prerequisites in the [README](../README.md) and copy the three items into place.
2. `./scripts/start_sql.sh`
3. Pick a restore point earlier than the newest log backup's file name (UTC), then run
   `TARGET=db_lab2 ./scripts/restore_drill.sh restore "<time>"`.
4. Start the app, sign in, open a recently seen patient and check the access log.
5. `./scripts/restore_drill.sh schedule`

Tested Dec 9, 2026 on an empty temporary server with test-database backups. The timed drill on `db_lab2`
by Kayden is in [the drill](demo-drill.md) and not yet done.

## 5. Emergency-access procedure (NFR-14, 164.312(a)(2)(ii))

The database has break-glass procedures and the reports show their use, but there is **no break-glass
screen** (US-20). Until there is one, a nurse or medical assistant who urgently needs more of a chart than
their role shows does this:

1. Ask any signed-in Provider to open the chart. The view is recorded under the Provider's name.
2. If no Provider is available, ask the Practice Manager to create the printable patient record
   (**Reports**, patient record export). The export is recorded with the patient.
3. Write in the emergency-access log (paper, kept by the Practice Manager): date and time, who needed it,
   who opened it, patient MRN, reason.
4. Shred the printout when the emergency ends.
5. The Practice Manager compares the log with the access report within one business day.

Nobody shares a password or uses another person's session, in an emergency or otherwise.

If no account can administer staff, whoever holds `.env` can reset a password from the server with
`manage.py changepassword`. Record who did it and why: this path writes no audit row.

## 6. Emergency-mode operation (164.308(a)(7)(ii)(C))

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

## 7. Incident response

1. **Contain:** disable the account, stop the app, or disconnect the computer.
2. **Preserve:** take a log backup; do not delete anything.
3. **Assess:** run the access and security reports for the period; list the patients involved.
4. **Notify:** the Practice Manager decides on notification under the HIPAA Breach Notification Rule,
   with legal advice.
5. **Recover and review:** restore if needed, rotate the passwords in `.env`, write down what changed.

## 8. Practice responsibilities (not done by software)

Staff training and sanctions, physical and workstation security, malware protection, a signed business
associate agreement with any hosting provider, an off-site copy of backups and keys, and a yearly review of
this plan with one restore test.
