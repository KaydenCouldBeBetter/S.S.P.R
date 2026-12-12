# 5. Security, Recovery and Test Evidence

DB Lab 2: Secure Patient Records System for Primary Care  
Kayden Streiff · CISY 8503 · Prof. Evan Enke · December 11, 2026

This document shows how the system is designed to support HIPAA Security Rule safeguards, what risks remain,
how recovery works, and what testing backs each claim. The system is **not certified**, and no software alone
makes a practice compliant. The data is synthetic. The detailed procedures are in the
[security and data recovery plan](../security-recovery-plan.md); this document summarizes them and adds the
evidence.

## 5.1 Safeguards and how each is supported

```mermaid
flowchart TB
  L1["1 Identity: one account per person, authenticator code, lockout"]
  L2["2 Session: 15-minute idle lock, 12-hour limit, CSRF, HTTPS"]
  L3["3 Application: role check on every view, opaque handles in URLs"]
  L4["4 Database: 7 runtime users, EXECUTE only, caller re-checked"]
  L5["5 Integrity: temporal history, no deletes, stale-save refusal"]
  L6["6 Audit: append-only ledger, written before data returns"]
  L7["7 Encryption and recovery: forced TLS, TDE, AES-256 backups, restore"]
  L1 --> L2 --> L3 --> L4 --> L5 --> L6 --> L7
```

| HIPAA safeguard | Citation | How it is supported |
|---|---|---|
| Unique user identification | 164.312(a)(2)(i) | One account per person, one role per account; every audit row names one person |
| Emergency access | 164.312(a)(2)(ii) | Break-glass chart with a required reason, audited, listed on the Practice Manager's reports; written fallback procedure |
| Automatic logoff | 164.312(a)(2)(iii) | Lock after 15 idle minutes; full sign-in after 12 hours. Limits: hiding an open page needs JavaScript, and typing alone does not count as activity |
| Encryption at rest | 164.312(a)(2)(iv) | Backups AES-256; Azure SQL encrypts by default; local TDE built but **not yet on** for `db_lab2` |
| Audit controls | 164.312(b) | Procedures audit before they return data; append-only ledger tables; access reports by patient and by user |
| Integrity | 164.312(c)(1) | Temporal history, no hard deletes, `rowversion` stale-save refusal |
| Person authentication | 164.312(d) | Password, authenticator code and lockout |
| Transmission security | 164.312(e)(1) | SQL Server forces TLS 1.2 or 1.3; HTTPS redirect, HSTS and secure cookies in non-local settings |
| Access control | 164.312(a)(1), 164.308(a)(4) | Role-to-data matrix enforced by database grants and tested cell by cell |
| Minimum necessary | 164.502(b), 164.514(d) | Seven fixed roles; no SSN or email collected |
| Contingency plan | 164.308(a)(7) | Encrypted backups every 30 minutes, tested restore, 1-hour RPO and 4-hour RTO targets, emergency-mode procedure |
| Record requests | 164.524, 164.526 | Patient record export (RPT-9, audited); appended amendments |

## 5.2 Risk register

| Risk | Safeguard in place | What is left |
|---|---|---|
| Guessed or stolen password | 12-character minimum, authenticator code, lockout after 5 failures in 15 minutes | Phishing of a live code |
| Unattended workstation | Lock after 15 idle minutes; sign in again after 12 hours | The server refuses protected pages when idle, but cannot hide a page already on screen without JavaScript; the workstation's screen lock is the backstop |
| Session taken over from the database | Session data encrypted; only `web_app` can read the `web` schema; idle lock and 12-hour limit apply | **Known limit:** Django stores each session key in plain text in `web.django_session`. Whoever reads it can use a session that is not locked or expired |
| Former staff access | Disabling an account ends its session on the next request | Someone has to disable the account |
| Staff snooping | Every chart view and change audited; access reports by patient and by user | Review is manual; nothing alerts |
| Reaching data outside the role | Server-side role checks; one database user per role with `EXECUTE` only | An attacker who takes the web server holds every role's password |
| SQL injection | Parameterized stored procedures only; no dynamic SQL found in the Dec 9 sweep | New code must keep to this |
| Cross-site request forgery | Django CSRF checks on every form post; tests for the `Origin` header | None known |
| Changed or deleted audit rows | Append-only ledger tables | Ledger verification is not scheduled; no separate server audit |
| Mistake or corruption | Temporal history, no hard deletes, point-in-time restore | Up to 30 minutes between log backups |
| Ransomware or lost computer | Encrypted backups kept outside the database volume | **Backups, keys and `.env` are on the same computer. No off-computer copy** (accepted limit, Dec 11) |
| Disk or database file theft | Backups encrypted; database listens on loopback; TDE built and tested | **Local `db_lab2` is not TDE-encrypted.** Azure is |
| Network interception | Forced TLS 1.2 or 1.3 to the database; HTTPS-only on Azure | **Local web traffic is plain HTTP** on loopback; local database clients do not verify the certificate |

## 5.3 Test evidence

All results below are from the [test log](../test-log.md), which holds the commands, environments and what was
not tested. They are automated checks unless the row says otherwise.

### Environments used

| Environment | Used for |
|---|---|
| Fedora 44, rootless Podman, SQL Server 2025 CU11, ODBC Driver 18, Python 3.13, Django 6.1.4 | The supported environment: Sprint 1 and the Dec 9 and 10 runs |
| Apple Silicon macOS, Docker SQL Server, ODBC Driver 18 | Sprint 2 feature branches (Dec 6 to 8), some with adapted scripts |
| Azure App Service and Azure SQL Database (Dec 11) | Deployment checks: settings, users, grants, ledger and history confirmed; test suites not run there |

### Results

| Date | What ran | Result |
|---|---|---|
| Dec 2 | Empty-server exit test, two rounds, T-SQL suites and Django checks | 328 passed, 0 failed, under 2 minutes |
| Dec 2 | Performance on about 1,000 patients and 5,000 visits | Slowest screen 51 ms; slowest report 123 ms (limits 2,000 and 5,000 ms) |
| Dec 6 | Staff administration (Mac) | 392 SQL checks; 12, 12 and 14 isolated tests |
| Dec 8 | Reports, all nine (Mac) | 86 report checks, 171 Django tests; later 208 tests and 88 checks after opaque offers |
| Dec 8 | Intake and flags (Mac) | 769 and 771 setup checks including all 432 permission cells; 14 focused tests |
| Dec 8 | Amendments and Today (Mac) | 755 setup checks including 416 permission cells; 37 live checks |
| Dec 9 | Setup and all suites on Fedora (`db_lab2_test`) | **842 setup checks, 0 failed**; 243 Django tests; reports 88; vitals 62 |
| Dec 9 | Visit note, clinical lists, problems | 101, 48 and 35 checks, 0 failed |
| Dec 9 | Sign-in, first sign-in, session lock, staff admin, staff home | 12, 12, 17, 14 and 10 tests, 0 failed |
| Dec 9 | Form saves in a real browser (Chromium, scripted) | One save on each layout, no CSRF refusal. **Not hand acceptance** |
| Dec 9 and 10 | Backup and point-in-time restore on test databases, including an empty server and a TDE-encrypted database | Passed; the TDE restore refused until the certificate was loaded |

The `axes.W006` warning prints in every Django run. Lockout is by username on purpose.

### Security sweep (NFR-19, NFR-20), Dec 9, with the dependency scan of Dec 11

| Check | Result |
|---|---|
| Each `.env` value against tracked and untracked files and all Git history | None found |
| Pattern scan for literal passwords, keys and tokens | One false positive |
| `manage.py check --deploy` (local settings) | Warnings only for HTTPS settings that local settings turn off, and `axes.W006` |
| `csrf_exempt` use | Report views only; `csrf_protect` runs after the role check |
| Dynamic SQL in `database/*.sql` | None found |
| SQL Server accepting unencrypted connections | Found, then fixed with forced encryption; checked in every setup run |
| Database encrypted at rest | Not locally (built, not on); yes on Azure |
| Dependency vulnerability scan (rerun Dec 11, `pip-audit`, 30 pinned packages) | No known vulnerabilities found. Covers known advisories on that date; not the SQL Server image or the Azure platform |
| Independent review of the final diff | **Not run** |

### What the tests do not cover

- Hand acceptance by role: nine checks, all blank in the test log.
- Many users at the same moment. Stale saves were tested one after another.
- Cancelling a read partway; ledger digest verification.
- The full SQL and web suites on Azure, and the screens past authenticator enrollment on Azure.
- Timed walkthroughs (NFR-15).
- A run on the exact submitted commit. The last full recorded runs are Dec 9 and 10; later changes have focused
  runs in the test log.

## 5.4 Backup and recovery

**Targets:** lose at most 1 hour of data (RPO) and be working again within 4 hours (RTO).

```mermaid
flowchart LR
  F["00:00 UTC<br/>first run of the day:<br/>full backup"] --> L1["00:30<br/>log backup"] --> L2["01:00<br/>log backup"] --> L3["every 30 minutes<br/>through 23:30"]
  L3 --> V["after each run:<br/>RESTORE VERIFYONLY"]
```

| Item | Setting |
|---|---|
| Schedule | `systemd` user timer every 30 minutes; the first run each UTC day is a full backup, later runs are log backups |
| Encryption | AES-256 with the server certificate `db_lab2_backup_cert` |
| Keys | Backup and TDE certificates, each with its private key, in `~/db-lab-2-keys`; their passwords in `.env` |
| Check | `RESTORE VERIFYONLY` after every backup |
| Retention | Nothing pruned; a full backup is about 19 MB a day |
| Monitoring | None. Check the service log each working day |
| Azure | Automatic backups with 7-day point-in-time restore on locally redundant storage; no restore run on Azure |

```mermaid
flowchart LR
  M["Mistake at time T"] --> N["Note the UTC time just before T"]
  N --> R["restore_drill.sh restore T<br/>builds db_lab2_restore, leaves db_lab2 alone"]
  R --> C["Check the restored copy"]
  C --> D{"Copy values back,<br/>or switch the app?"}
  D --> E["Switching loses what was entered<br/>after the restore point"]
```

A restore onto a new computer needs three things: the backup folder, the key folder and `.env`. Without
all three the backups cannot be read. The restore was tested on an empty temporary server. **The timed drill
on `db_lab2` by me is not done.**

## 5.5 Encryption

**In transit.** `database/server/mssql.conf` sets `forceencryption = 1` and `tlsprotocols = 1.2,1.3`, so a
client that cannot encrypt is refused. A check in every setup run confirms this. Local clients encrypt but do
not verify the container's self-signed certificate, which I accepted because the port is bound to
127.0.0.1. The non-local settings (and Azure) verify the certificate.

**At rest.** `scripts/enable_tde.sh` turns on transparent data encryption in two passes. The first exports
the certificate and stops, so the key can be copied off the computer before anything is encrypted. The
second proves the exported pair opens, then encrypts. This is built and tested on disposable databases but
**not yet run on `db_lab2`**. After TDE is on, earlier log records stay readable until SQL Server reuses
that part of the log.

## 5.6 Emergency access and emergency mode

**Break-glass (US-20).** A nurse or medical assistant who urgently needs more of a chart opens **Emergency
access**, confirms the patient, types a reason of at least 10 characters and gets a read-only chart under their
own name. Access ends on request, after 4 hours, at sign-out, or when they start access for another patient.
The Practice Manager reviews each use within one business day on **Security events** and **Who opened a
patient's record**.

**If the emergency page is unavailable:** ask any signed-in Provider to open the chart; if none is available,
the Practice Manager prints the record from **Export a patient's record**. Keep a paper log (date and time,
who needed it, who opened it, MRN, reason), shred the printout afterwards, and compare the log with the access
report within one business day. Nobody shares a password or uses another person's session.

**Downtime (164.308(a)(7)(ii)(C)).** The Practice Manager declares downtime and notes the time. Front Desk
keeps a paper arrival list and clinicians use paper forms. Recovery tries, in order: restart the app, restart
the database, restore, rebuild on another computer. After recovery, staff enter the paper records, note
"downtime entry" in the change reason, and shred the paper once checked.

## 5.7 Incident response

1. **Contain:** disable the account, stop the app or disconnect the computer.
2. **Preserve:** take a log backup and delete nothing.
3. **Assess:** run the access and security reports for the period and list the patients involved.
4. **Notify:** the Practice Manager decides on notification under the HIPAA Breach Notification Rule, with
   legal advice.
5. **Recover and review:** restore if needed, rotate the passwords in `.env` or App Service settings, and write
   down what changed.

## 5.8 Access review

The Practice Manager reviews weekly: **Security events** (failed sign-ins, lockouts, denials, account changes),
**Access log by user** (after-hours access), and on any complaint **Access log by patient**. Audit rows and
this documentation are kept at least 6 years.

## 5.9 What stays with the practice

Software cannot do these: staff training and sanctions, physical and workstation security, malware
protection, a signed business associate agreement with any hosting provider, an off-site copy of backups and
keys, and a yearly review of the plan with one restore test.

## 5.10 Known gaps, in one list

| Gap | Effect | Status |
|---|---|---|
| Backups, certificates and `.env` on one computer | Losing it loses everything | Accepted limit for this lab (Dec 11) |
| TDE not on for local `db_lab2` | A copied volume is readable | Built and tested; run the two-pass script |
| Local web traffic over HTTP | Acceptable only on loopback | HTTPS on Azure |
| Session keys stored in plain text in the database | A database reader can use a live session | Documented limit |
| Ledger verification not scheduled; no alerting | Suspicious access found only by manual review | Documented |
| No independent review of the final diff | Changes since Dec 9 unreviewed by anyone else | **Not run** |
| No hand acceptance by role; no timed drill or walkthroughs | Usability and recovery claims rest on scripts | **Open** |
| Backup failure raises no alert | Could go unnoticed | Documented |
| No button to mark a visit roomed or in progress | Today shows "Checked in" until signing | Documented |
