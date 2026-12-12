# Demo script (about 15 minutes)

Runs locally on `db_lab2`; the live Azure site works too ([details](azure-deployment.md)). All data is synthetic. Rehearse once; the rows have not been run by hand yet.

**Before:** `./scripts/start_sql.sh`, start the server ([drill](demo-drill.md), section 0), sign in once as
each account so authenticator enrollment is done, and check
`systemctl --user list-timers db-lab-2-backup.timer`. Use separate browser profiles or private windows for
the accounts.

| Min | Account | Show | Say |
|---|---|---|---|
| 1 | | The problem: shared logins, unread audit logs, untested backups | The system is designed to support HIPAA Security Rule safeguards |
| 3 | `rfontaine` | Search, duplicate warning on registration, check-in | Front Desk sees no clinical data |
| 2 | `tsalas` | Today, intake, a high blood pressure warning, flag a medication | The MA can flag but not edit |
| 2 | `jbeck` | Resolve the flag, add an allergy, mark the list reviewed | Every change keeps its history |
| 3 | `mwhitcomb` | Summary, dose history, note, diagnosis, sign, addendum | A signed note cannot be rewritten |
| 1 | `sivers` | Billing report and CSV; open a chart URL and be refused | Refused by the app and by the database |
| 2 | `lmercer` | Access log for the patient just seen | Everything you watched is in it |
| 1 | Terminal | Encrypted backups, timer, the restore result from the drill | Targets: 1 hour of data, 4 hours to recover |

**State the gaps before being asked:** backups on one computer, TDE built but not yet turned on for `db_lab2`,
HTTP on loopback, not on Azure.

**Likely questions**

- *Why stored procedures?* The runtime users cannot touch tables, so the app cannot skip the audit.
- *What stops the app lying about who is acting?* The user's role must match the database user. A taken-over
  web server could still act within any role.
- *Could a DBA erase a log entry?* Not with `UPDATE` or `DELETE`; the audit tables are append-only ledger tables.
- *What do you need to restore on a new computer?* The backups, the certificate files and `.env`.
