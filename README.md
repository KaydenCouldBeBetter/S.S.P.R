# DB Lab 2: Secure Patient Records System for Primary Care

A SQL Server database and Django web application that stores and manages patient records, treatment and
history for a small primary-care practice, with role-based access, auditing and reports. Designed to
support HIPAA Security Rule safeguards.

| | |
|---|---|
| Course | CISY 8503 Applied Database Management, Alfred State College, Fall 2026 |
| Student | Kayden Streiff |
| Professor | Prof. Evan Enke |
| Live demo | https://db-lab-2-demo-2b666b.azurewebsites.net (Azure free tier, synthetic data; [details](docs/azure-deployment.md)) |
| Status | Sprint 2 built and merged. Requirements approval was recorded Dec 6. Hand acceptance by role and final approval are open |

> **Synthetic data only.** Every patient, visit and staff member is invented. The reference practice,
> Hollow Pine Family Medicine, is fictional. Never load real patient or staff information into any copy of
> this system, its tests, logs or issues.

## Contents

- [What it does](#what-it-does)
- [Architecture](#architecture)
- [Prerequisites](#prerequisites)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Testing](#testing)
- [Security and HIPAA safeguards](#security-and-hipaa-safeguards)
- [Operations](#operations)
- [Repository layout](#repository-layout)
- [Documentation](#documentation)
- [Development workflow](#development-workflow)
- [Maintainer and license](#maintainer-and-license)

## What it does

Seven staff roles each see only what their work needs:

| Role | Main work |
|---|---|
| Front Desk | Register and find patients, update contact details, check patients in |
| Medical Assistant | Room patients, record intake and vitals, flag list discrepancies |
| Nurse | Reconcile medications and allergies, resolve flags |
| Provider | Chart summary, problems, visit notes and diagnoses, signing and amendments |
| Billing | Billing reports, with no clinical notes or vitals |
| Practice Manager | Visit volume, access logs, patient record export, practice settings |
| System Admin | Staff accounts, lockouts and password resets, with no access to patient data |

Across every role:

- **Sign-in:** a 12-character password minimum, an authenticator code (TOTP) and recovery codes, a lockout
  after 5 failures in 15 minutes, a screen lock after 15 minutes idle, and a full sign-in again after 12
  hours.
- **Least privilege in the database:** each role connects as its own database user that can only run the
  stored procedures granted to it. No runtime user can read a table directly.
- **Audit:** every chart view, change, refusal, export and sign-in event is written to append-only ledger
  tables.
- **History:** clinical tables keep every past version. Wrong entries are marked in error, never deleted.
- **Emergency access:** a break-glass chart with a required reason, recorded for review.
- **Reports:** nine reports (RPT-1 to RPT-9), including access logs by patient and by user.

## Architecture

```mermaid
flowchart LR
  B["Staff browser"] -->|"HTTP, loopback"| D["Django 6.1 app"]
  D -->|"one database user per role,<br/>TLS, EXECUTE only"| P["api / rpt stored procedures"]
  P --> C[("Clinical tables<br/>with history")]
  P --> L[("Audit ledger")]
  subgraph S["SQL Server 2025 container (Podman)"]
    P
    C
    L
  end
```

- **Database:** SQL Server 2025 CU11 in a rootless Podman container, listening on `127.0.0.1:1433` only.
  Schema, procedures, grants and seed data are numbered, re-runnable T-SQL scripts in `database/`.
- **Application:** Django 6.1 with django-allauth (sign-in and MFA) and django-axes (lockout). Clinical
  pages call parameterized stored procedures and never build SQL from strings.
- **Hosting:** Azure App Service (Linux, free tier) and Azure SQL Database (free offer), deployed Dec 11, 2026
  ([as built](docs/azure-deployment.md)). The local Podman setup stays the development and fallback copy.

The full data-flow diagram is in [docs/design/architecture.md](docs/design/architecture.md). The stack
decision is in [ADR 0001](docs/adr/0001-stack.md).

## Prerequisites

- Fedora Linux on x86-64 is the supported host. Automated checks also ran on Apple Silicon macOS with a Docker
  SQL Server on Dec 6 and 8, 2026, some with adapted scripts ([test log](docs/test-log.md)); that setup is not
  supported.
- Python 3.13, Podman with `podman compose`, Microsoft ODBC Driver 18 and `mssql-tools18`.
- Enough free memory for SQL Server, which `compose.yaml` caps at 3 GB.
- An authenticator app (any TOTP app) to sign in.

One-time setup:

```bash
curl -fsSLO https://packages.microsoft.com/config/rhel/10/packages-microsoft-prod.rpm
sudo dnf install -y ./packages-microsoft-prod.rpm && rm packages-microsoft-prod.rpm
sudo ACCEPT_EULA=Y dnf install -y msodbcsql18 mssql-tools18 unixODBC-devel python3.13 python3-pip podman
systemctl --user enable --now podman.socket   # used by `podman compose`
```

Starting the container accepts the SQL Server Developer edition license terms.

## Quick start

Run these from the repository root.

```bash
# 1. Python environment and local secrets
python3.13 -m venv .venv && .venv/bin/pip install -r app/requirements.txt
python3 scripts/make_env.py        # writes random passwords to .env (mode 600, gitignored)

# 2. Database: starts the container, then builds db_lab2 with schema, roles,
#    procedures, grants, synthetic staff and 1,000 synthetic patients
./scripts/setup_local.sh

# 3. Give a synthetic staff account a password (seeded accounts have none)
set -a; . ./.env; set +a
.venv/bin/python app/manage.py changepassword rfontaine

# 4. Run the app
.venv/bin/python app/manage.py runserver 127.0.0.1:8000 --insecure
```

Open <http://127.0.0.1:8000> and sign in. The first sign-in enrolls the authenticator app. `--insecure`
only lets the local server send stylesheets while debug is off.

Synthetic accounts, one per role: `rfontaine` (Front Desk), `tsalas` (Medical Assistant), `jbeck` (Nurse),
`mwhitcomb` (Provider), `sivers` (Billing), `lmercer` (Practice Manager), `itcontract` (System Admin).
The full list is in `app/accounts/management/commands/seed_staff.py`.

To stop: `podman compose down` stops the database and keeps its data. Adding `-v` **deletes** the data.

## Configuration

All settings come from environment variables. Locally they live in `.env`, which
`scripts/make_env.py` creates from the names in [`.env.example`](.env.example). The scripts read `.env`
themselves. Load it with `set -a; . ./.env; set +a` before running `manage.py` directly.

**Required** (generated by `make_env.py`):

| Variable | Used for |
|---|---|
| `MSSQL_SA_PASSWORD` | SQL Server administrator. Setup scripts and tests only, never the app |
| `DB_DEPLOY_PASSWORD` | `deploy` user: migrations, schema scripts and seed data |
| `DB_WEB_APP_PASSWORD` | `web_app` user: sign-in, sessions, MFA and lockout tables |
| `DB_RT_PROVIDER_PASSWORD`, `DB_RT_NURSE_PASSWORD`, `DB_RT_MA_PASSWORD`, `DB_RT_FRONTDESK_PASSWORD`, `DB_RT_BILLING_PASSWORD`, `DB_RT_MANAGER_PASSWORD`, `DB_RT_SYSADMIN_PASSWORD` | One runtime database user per role |
| `DJANGO_SECRET_KEY` | Django signing, and encryption of session data and MFA secrets. Keep it stable: a new value signs everyone out and leaves stored MFA secrets unreadable |
| `DB_BACKUP_MASTERKEY_PASSWORD`, `DB_BACKUP_CERT_PASSWORD` | Backup encryption keys (`scripts/restore_drill.sh`) |
| `DB_TDE_CERT_PASSWORD` | Database encryption certificate (`scripts/enable_tde.sh`) |

**Optional:**

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_SETTINGS_MODULE` | `config.settings.local` | Settings module, see below |
| `DB_NAME` | `db_lab2` | Database to use, for example `db_lab2_test` |
| `DB_HOST`, `DB_PORT` | `127.0.0.1`, `1433` | SQL Server address |
| `DJANGO_SESSION_IDLE_SECONDS` | `900` | Idle time before the screen locks |
| `DJANGO_SESSION_MAX_SECONDS` | `43200` | Absolute session length |
| `DJANGO_LOCKOUT_FAILURE_LIMIT`, `DJANGO_LOCKOUT_MINUTES` | `5`, `15` | Account lockout threshold and duration |

**Settings modules** in `app/config/settings/`:

| Module | Use |
|---|---|
| `local` | Local serving over loopback HTTP; trusts the container's self-signed certificate |
| `validation_local` | Test scripts. Refuses any database other than `db_lab2_test` |
| `migration_local`, `migration` | Migrations as `deploy`, locally and against a certificate-verified server |
| `base` | Non-local serving: HTTPS redirect, HSTS, secure cookies, certificate-verified database TLS |

## Testing

| Command | What it checks |
|---|---|
| `./scripts/setup_local.sh db_lab2_test --reset` | Rebuilds the disposable test database, then runs the T-SQL suites (`database/tests/`) and the Django checks against real role users. Stops on any `FAIL` |
| `./scripts/verify_empty_server.sh` | Exit test: builds everything twice on a throwaway, empty server (port 1434), then removes it |
| `.venv/bin/python app/tests/<name>_test.py` | Isolated tests that need no SQL Server (in-memory SQLite, or no database at all): sign-in auditing, first sign-in, password reset, session lock, staff admin, staff home, break-glass hold |
| `./scripts/check_tde_keys.sh` | Encryption-key handling on its own throwaway server (port 1435) |

Tests write permanent audit rows, so they run only against `db_lab2_test`. `--reset` is refused for any
other database. Results and dates are recorded in [docs/test-log.md](docs/test-log.md).

## Security and HIPAA safeguards

The system is designed to support HIPAA Security Rule safeguards. It is not certified, and no software
alone makes a practice compliant.

| Safeguard | How it is supported |
|---|---|
| Unique user identification, §164.312(a)(2)(i) | One account per person, one role per account |
| Emergency access, §164.312(a)(2)(ii) | Break-glass chart with a required reason, audited and reported |
| Automatic logoff, §164.312(a)(2)(iii) | Screen lock after 15 minutes idle; full sign-in after 12 hours. The server locks the next request to a protected page, unless the 12-hour limit has passed, which asks for a full sign-in. Limits: hiding the open page needs JavaScript (without it the page stays visible until someone navigates), and typing alone doesn't count as activity ([session lock](docs/session-lock.md)) |
| Encryption at rest, §164.312(a)(2)(iv) | AES-256 encrypted backups; transparent data encryption through `scripts/enable_tde.sh` |
| Audit controls, §164.312(b) | Every procedure audits before it returns data; append-only ledger tables; access reports by patient and user |
| Integrity, §164.312(c)(1) | Temporal history on clinical tables, no hard deletes, row versions that refuse stale saves |
| Authentication, §164.312(d) | Password, authenticator code and account lockout |
| Transmission security, §164.312(e)(1) | SQL Server forces TLS 1.2 or 1.3; non-local settings redirect to HTTPS and send HSTS |
| Contingency plan, §164.308(a)(7) | Encrypted backups every 30 minutes, a timed restore drill, 1-hour RPO and 4-hour RTO targets |

**Known gaps** (details and owners in the [security and recovery plan](docs/security-recovery-plan.md)):

- Backups, encryption certificates and `.env` are on the same computer, with no off-computer copy.
- Local web traffic is plain HTTP on loopback.
- TDE is built and tested but not yet turned on for `db_lab2`.
- Ledger verification is not scheduled, and nothing alerts on suspicious access; review is manual.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Operations

- **Backups and restore:** `scripts/restore_drill.sh` makes the backup keys, schedules backups with a
  systemd user timer, and restores to a point in time into a separate database. The procedure is in
  [docs/demo-drill.md](docs/demo-drill.md) and section 4 of the
  [security and recovery plan](docs/security-recovery-plan.md).
- **Encryption at rest:** `scripts/enable_tde.sh` runs in two passes. The first exports the certificate
  and stops, so the key can be copied off the computer before anything is encrypted. The steps are in
  section 5 of the security plan.
- **Azure deployment:** deployed on the free tier. What runs where, security settings, limits and how to
  redeploy are in [docs/azure-deployment.md](docs/azure-deployment.md); the research is in the
  [Azure deployment plan](docs/azure-deployment-plan.md).
- **Database build details:** script order, what each script does and why, and the MFA encryption cutover
  are in [database/README.md](database/README.md).

## Repository layout

| Path | Contents |
|---|---|
| `app/` | Django project: `accounts` (sign-in, MFA, staff admin), `patients`, `clinical`, `reports`; `requirements.txt` is pinned |
| `app/tests/` | Django checks against real role users (`check_*.py`) and isolated SQLite tests (`*_test.py`) |
| `database/` | Numbered T-SQL scripts, server configuration (`server/mssql.conf`) and T-SQL test suites |
| `scripts/` | Setup, backup and restore, encryption, synthetic-data generation, and the environment spike |
| `docs/` | Design, decisions, feature contracts, user guides, operations and course deliverables |
| `compose.yaml` | The local SQL Server container |

## Documentation

Start with the [documentation index](docs/README.md). The most-used documents:

- [Cover page](docs/cover-page.md) and [self-evaluation](docs/self-evaluation.md) for the course submission
- [User guides](docs/user-guides/README.md), one per role
- [Architecture](docs/design/architecture.md), [data dictionary](docs/design/data-dictionary.md) and
  [ADR 0001](docs/adr/0001-stack.md)
- [Security and recovery plan](docs/security-recovery-plan.md)
- [Test log](docs/test-log.md)

## Development workflow

Work happens on short-lived branches, one story at a time, and merges to `main` by pull request.
`main` stays runnable. Branch, commit and review rules are in [CONTRIBUTING.md](CONTRIBUTING.md). Rules
for AI coding agents are in [AGENTS.md](AGENTS.md) and `.claude/rules/`.

## Maintainer and license

Maintained by Kayden Streiff as coursework for CISY 8503. Questions go through the repository's GitHub
issues. Never include real patient information in an issue.

Copyright © 2026 Kayden Streiff. All rights reserved. See [LICENSE](LICENSE).
