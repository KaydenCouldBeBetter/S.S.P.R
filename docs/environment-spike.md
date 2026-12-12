# Environment spike report

Run Dec 2, 2026 on Fedora 44 (kernel 7.3.6, Ryzen 5 5600X), rootless Podman 5.8.9,
SQL Server 2025 RTM-CU11 Enterprise Developer, ODBC Driver 18.7, Python 3.13.18.
Raw output: [environment-spike-output.txt](environment-spike-output.txt). Requirements were later approved (Dec 6).

## Results

| ID | Check | Result |
|---|---|---|
| A1 | 40 stop/start cycles: restarts every time, data kept | PASS (no crash signatures) |
| A2 | Every one of those stops exits 0 and logs a normal shutdown | PASS, after a fix (below) |
| B | `sqlcmd` + ODBC 18, encrypted session | PASS |
| C | Contained users sign in | PASS |
| D | Temporal table returns every version | PASS |
| E | Ledger `UPDATE`/`DELETE` refused, even as `dbo` (error 37359) | PASS |
| F | `EXECUTE`-only user reads via procedure; direct `SELECT` gets 229 | PASS |
| G | Actor check rejects wrong role, disabled user, unknown user | PASS |
| H | Denials leave audit rows; procedure refuses a caller transaction | PASS |
| I | No `DELETE` for runtime users; `web_app` can't read clinical data or delete accounts | PASS |
| J | Django, allauth and axes migrate into `web` | PASS |
| K | `StaffUser.id` is `int`; `clinical` foreign key works | PASS |
| L | Four Django aliases, four users, separate permissions | PASS |
| M | C to L repeated with `mssql-python` | PASS |

What A does not show: the startup crash is intermittent (reported near 2% of starts on another build),
so 40 clean starts lower the concern but don't rule it out. The restart policy stays.

## Found and fixed during the spike: stopping a server that wasn't ready

The first readiness check waited only for `master` to accept a sign-in. Earlier runs, all with that check:

| Run | Observed |
|---|---|
| 20 cycles | Passed its criteria; it didn't record abnormal exits, and only cycles 7 to 20 (all exit 0) were reviewed |
| 20 cycles | Cycles 3 to 7 exited 243 or 17 |
| 16 cycles (with and without a 20 s pause) | All exit 0 |
| 30 cycles | Cycles 26 to 30 exited 243 or 17; the data check then failed because `db_persist` wasn't open yet |

Afterwards all databases were online, the marker rows were present, `DBCC CHECKDB` on `db_persist`,
`db_spike` and `msdb` reported nothing, and there was no out-of-memory kill. `wait_for_sql` now waits until
every database can be opened; the next 40 cycles all ended normally. The likely cause is that stops arrived
during startup. That fits the evidence but isn't proven, because the failures were intermittent.

Keep for Sprint 1: setup scripts use `wait_for_sql`, and don't stop the container right after starting it.

## Plain-language notes

**`compose.yaml`** runs one SQL Server container, reachable only from this machine, with data in a named
volume. The image is pinned so it can't change between now and the demo.
*Enke might ask:* "Why a container instead of installing SQL Server?" Fedora isn't a supported platform
for a native install, and the container gives the same setup on any machine.

**`scripts/make_env.py`** writes random passwords to `.env`, which Git ignores. Nothing secret is in the code.
*Enke might ask:* "Where do the passwords live in Azure?" In App Service settings.

**`00_spike_setup.sql`** builds a disposable database with contained users, so passwords live in the database
and not in server logins. *Enke might ask:* "What's a contained user?" One that authenticates to a single
database, which also works on Azure SQL Database.

**`01_spike_objects.sql`** creates one temporal table, one ledger table and one procedure in the pattern the
real procedures will use: check the caller, write the audit row, then return data.
*Enke might ask:* "How can a user read a table they have no permission on?" Ownership chaining: the procedure
and table share an owner (`dbo`), so SQL Server checks only `EXECUTE` on the procedure.

**Why the procedure refuses a caller's transaction:** a rollback would erase the denial's audit row.
Rejecting the call outright is simpler than SQL Server workarounds such as loopback connections.
*Enke might ask:* "Could someone hide a failed access attempt by rolling it back?" Not through this procedure,
which won't run inside their transaction.

**`02_spike_checks.sql`** impersonates each user with `EXECUTE AS` and expects specific errors, so a
permission that is too loose shows up as FAIL. *Enke might ask:* "How do you know the ledger table works?"
The test tries to change it as `dbo` and gets error 37359.

**`django_spike/`** proves Django migrates into `web` as `deploy`, and that each connection alias really
signs in as a different database user. *Enke might ask:* "Why several connections?" So the database itself
enforces each role, not only the Python code.

## Open items

- **Kayden to decide (Sprint 2):** Django's base user model adds an `email` column to `StaffUser`, which the
  data dictionary doesn't list. Recommendation: remove it if allauth works cleanly without it, since no story needs it.
- **Design wording:** "no `DELETE` grant to anyone" should say no `DELETE` outside `web`; Django sessions need it.
  `DELETE` on `web.StaffUser` is explicitly denied.
- **Procedure helper (Sprint 2):** the app must drain all result sets so a late error isn't missed.
- **Not tested:** MacBook container (Friday), Azure SQL Database, App Service.
- `00`/`01` use settings meant for the local server; confirm the Azure variant before deploying.
