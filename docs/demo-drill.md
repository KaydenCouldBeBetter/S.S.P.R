# Browser walkthrough and restore drill

For Kayden, run together on the demo database `db_lab2`. All data is synthetic.
Run commands from the repository root.

**To get help in a new agent session, paste:** "Help me run `docs/demo-drill.md`. I do the browser steps
and tell you what I see; you run the drill commands, check the audit rows and record results in
`docs/test-log.md`. Don't set or ask for my passwords."

## 0. Before you start (you, once)

Have an authenticator app ready. The staff accounts have no password until you set one (12+ characters).

```bash
./scripts/start_sql.sh
set -a; . ./.env; set +a
for u in rfontaine tsalas jbeck mwhitcomb sivers lmercer itcontract; do
  .venv/bin/python app/manage.py changepassword "$u"
done
.venv/bin/python app/manage.py runserver 127.0.0.1:8000 --insecure
```

Leave the server running and open <http://127.0.0.1:8000>. Each account enrolls its authenticator at first
sign-in. `--insecure` only makes this local server send the stylesheets while debug is off.

## Backups (already set up on this computer, Dec 9)

`./scripts/restore_drill.sh keys` made the backup certificate once, and `./scripts/restore_drill.sh schedule`
turned on a user timer that runs every 30 minutes: a full backup on the first run of each UTC day, a log
backup otherwise. Check it with `systemctl --user list-timers db-lab-2-backup.timer` and
`journalctl --user -u db-lab-2-backup.service -n 20`. Backups are AES-256 encrypted in `~/db-lab-2-backups`;
the certificate is in `~/db-lab-2-keys` and its passwords are in `.env`.

## 1. Set the restore point

| Step | Who | Do | Result |
|---|---|---|---|
| 1.1 | Terminal | `./scripts/restore_drill.sh full` | "backup set is valid", copy in `~/db-lab-2-backups` |
| 1.2 | `rfontaine` | Search a patient, **Open check-in**, set phone to 585-555-0101, check in with provider Whitcomb. Write down the patient | Saved; encounter `CheckedIn` |
| 1.3 | Terminal | `./scripts/restore_drill.sh now`. Write down the time (UTC) | This is the restore point |
| 1.4 | `rfontaine` | Change the same phone to 585-555-0102 (the "mistake") | Saved |
| 1.5 | Terminal | `./scripts/restore_drill.sh log` | Log backup copied |

## 2. Restore (any time after step 1.5)

```bash
./scripts/restore_drill.sh restore "<time from 1.3>"
DB_NAME=db_lab2_restore .venv/bin/python app/manage.py runserver localhost:8001 --insecure
```

Use `localhost:8001`, not `127.0.0.1`, so this sign-in doesn't replace your session on port 8000.
Sign in as `rfontaine` and open the patient from 1.2.

**Pass:** the restored copy shows 0101 and the check-in; port 8000 still shows 0102. Record the start and end
times, the seconds the script printed, and who did it. Targets: lose at most 1 hour of data, recover within
4 hours.

## 3. Walkthrough by role (port 8000)

Detailed steps are in the linked document. Do them in this order, because later rows use the visit from 1.2.

| # | Account | Check | Stories | Steps |
|---|---|---|---|---|
| 1 | `rfontaine` | Register a patient who matches an existing one; warning and reason required. No clinical data anywhere | US-07 to 10 | [front desk](front-desk-service.md) |
| 2 | `tsalas` | **Today** lists the visit; save intake and vitals; flag a medication; no edit of the lists | US-11 to 13, 27 | [intake](intake-flags.md), [vitals](vitals.md) |
| 3 | `jbeck` | Resolve the flag; add an allergy with reaction and severity; mark lists reviewed | US-14, 15 | [lists](clinical-lists.md) |
| 4 | `mwhitcomb` | Summary; change a dose and see history; add and resolve a problem; note, diagnosis, sign | US-16 to 19 | [visit](visit-note.md), [problems](problems.md) |
| 5 | `mwhitcomb` | Record an amendment on the signed visit; run follow-up and blood pressure reports | US-21, 22 | [amendments](amendments-worklist.md), [reports](reports.md) |
| 6 | `sivers` | Billing reports; no notes or vitals; Today and charts refused | US-23 | [reports](reports.md) |
| 7 | `lmercer` | Visit volume, both access logs, patient export, practice settings | US-24 to 26, 30 | [settings](practice-settings.md) |
| 8 | `itcontract` | Create an account, lock it with 5 bad passwords, unlock, disable | US-01, 02, 04 | [staff admin](staff-admin.md) |
| 9 | any | Leave idle 15 minutes; password alone returns you to the page | US-03, 06 | [session lock](session-lock.md) |

For each row, note pass or fail in the "Acceptance by hand" table in [test-log.md](test-log.md). For a
failure, write the account, page and what you saw. Don't paste patient details into the log.

## What this drill does not show

- The copies, the certificate and `.env` are all on this one computer, so none would survive losing this
  machine or ransomware on it. Say this plainly in the demo.
- Nothing prunes old backups or reports a failed scheduled run; someone has to look.
- Until `scripts/enable_tde.sh` is run for `db_lab2`, the database files are **not encrypted** at rest
  (NFR-08); only the backups are. See section 5 of the [security plan](security-recovery-plan.md).

**Enke might ask why the restore goes into a new database.** The live database stays untouched while the
restored one is checked, so a wrong restore point costs nothing.

**Enke might ask what you need to restore on a new server.** The backup files, the two certificate files
and `.env`. Without the certificate the backups cannot be read. Tested Dec 9 on an empty container with
test-database backups.
