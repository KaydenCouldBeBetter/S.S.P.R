# 3. Architecture and Data Flow

DB Lab 2: Secure Patient Records System for Primary Care  
Kayden Streiff · CISY 8503 · Prof. Evan Enke · December 11, 2026

This document shows how the system is put together, where patient data flows, and what protects each flow.
The data is synthetic. The system is designed to support HIPAA Security Rule safeguards and is not certified.

## 3.1 Design in one page

- **Two tiers, one rule.** A Django web application talks to SQL Server only by calling parameterized stored
  procedures. No page builds SQL from strings, and no runtime database user can read a table directly.
- **The database enforces the roles.** The application connects as one of seven runtime database users, chosen
  from the signed-in person's role. Each user holds `EXECUTE` on the procedures its role needs and nothing
  else. A bug in a view cannot reach a procedure the role was never granted.
- **Every procedure checks the caller again.** Each `api` and `rpt` procedure takes `@ActingUserId` and
  confirms the user exists, is active, and has the role matching the connection.
- **The audit trail is part of the read.** A procedure writes its audit row in the same transaction as the
  data it returns. If the audit insert fails, the procedure returns nothing.

## 3.2 Context

```mermaid
flowchart LR
  STAFF["Staff, seven roles:<br/>Front Desk, Medical Assistant, Nurse,<br/>Provider, Billing, Practice Manager,<br/>System Admin"]
  AUTH["Authenticator app<br/>(TOTP)"]
  SYS["DB Lab 2<br/>web application<br/>and database"]
  OUT["Printed record,<br/>billing CSV"]
  AUTH -.->|"six-digit code"| STAFF
  STAFF -->|"browser"| SYS
  SYS -->|"audited export"| OUT
```

Patients have no login. Nothing connects to outside systems: no claims, prescribing, labs or portal.

## 3.3 Components

```mermaid
flowchart LR
  B["Staff browser"] ==>|"HTTP on loopback locally<br/>HTTPS on Azure"| D
  subgraph D["Django 6.1 application"]
    A["accounts<br/>sign-in, MFA, lockout,<br/>session lock, staff admin"]
    PT["patients<br/>search, registration,<br/>check-in, rooming"]
    CL["clinical<br/>chart, notes, lists,<br/>amendments, break-glass"]
    RP["reports<br/>RPT-1 to RPT-9"]
  end
  A -->|"web_app, TLS"| W[("web schema<br/>accounts, sessions,<br/>MFA, lockout")]
  PT ==>|"role user, TLS, EXECUTE only"| P
  CL ==>|"role user, TLS, EXECUTE only"| P
  RP ==>|"role user, TLS, EXECUTE only"| P
  subgraph DB["SQL Server 2025 or Azure SQL Database"]
    W
    P["api and rpt<br/>stored procedures"]
    C[("clinical tables<br/>with history")]
    L[("audit ledger<br/>append-only")]
    R[("ref and app<br/>reference data, settings")]
  end
  P ==> C
  P ==> L
  P ==> R
  A -->|"sign-in events"| L
```

| Component | What it does | Why this way |
|---|---|---|
| Django 6.1 with django-allauth and django-axes | Sign-in, authenticator codes, recovery codes, lockout | Mature libraries for the hard authentication parts; I wrote the role checks and audit hooks around them |
| `accounts` app | Sign-in, MFA, session lock, staff accounts, password reset, staff home | Keeps identity code apart from clinical code |
| `patients`, `clinical`, `reports` apps | Pages for each workflow; every data call is a stored procedure | A page cannot reach data except through a procedure |
| `api` and `rpt` schemas | The only entry points for patient data | One place to grant, audit and test |
| `clinical` schema | Patient, encounter, vitals, medication, allergy, problem and amendment tables | History kept by the engine ([document 4](04-database-design.md)) |
| `audit` schema | `AuditEvent` and `BreakGlassAccess` ledger tables | The engine rejects updates and deletes, even from `dbo` |
| `web` schema | Django's own tables: accounts, sessions, authenticator secrets, lockout | The only schema the `web_app` user may touch |

## 3.4 How a request flows

### Sign-in

```mermaid
sequenceDiagram
  participant U as Staff member
  participant D as Django (accounts)
  participant W as web schema
  participant L as audit ledger
  U->>D: username and password
  D->>W: check hash, lockout counter
  alt locked out or wrong password
    D->>L: log failure or lockout
    D-->>U: refused
  else password correct
    D-->>U: ask for authenticator code
    U->>D: six-digit code or recovery code
    D->>W: verify code
    D->>L: log sign-in
    D-->>U: role home page
  end
```

The first sign-in enrolls the authenticator app. After 15 idle minutes the server locks the session and asks
for the password only. After 12 hours it asks for a full sign-in again. Five failures in 15 minutes lock the
account, and the lockout shows on the security events report.

### Reading a chart

```mermaid
sequenceDiagram
  participant U as Provider
  participant V as Django view
  participant P as api procedure (rt_provider)
  participant L as audit ledger
  participant C as clinical tables
  U->>V: open chart (opaque handle in the URL)
  V->>V: check signed in, MFA, not locked, role allowed
  V->>P: execute with @ActingUserId and patient ID
  P->>P: user exists, active, role matches connection?
  P->>L: write audit row (same transaction)
  P->>C: read into a temporary table
  P-->>V: commit, then return rows
  V-->>U: chart page
```

Two details matter here. The URL holds a random per-session handle, never a patient name or birth date.
Reads are held in a temporary table and returned only after the commit, so cancelling the request cannot
erase the audit row.

### Where each rule is enforced

| Rule | Application | Database |
|---|---|---|
| Role may use this page | View check | Grant on the procedure |
| Account is active | Session ends on the next request | Procedure checks the user on every call |
| Change keeps history | | Temporal tables copy the old row |
| Action is audited | Sign-in and denial events | Procedure writes the row before data returns |
| No injection | Parameterized calls only | No dynamic SQL in any script (swept Dec 9) |
| Stale saves refused | Form carries the row version | Procedure compares the `rowversion` value |

## 3.5 Deployment

The system runs in two places from the same code. The local Podman setup is the development and fallback
copy. The Azure deployment is the live demo.

Local, for development and as the fallback:

```mermaid
flowchart LR
  LB["Browser"] -->|"HTTP, loopback only"| LD["Django :8000"]
  LD -->|"TLS, role users"| LS[("SQL Server 2025 container<br/>127.0.0.1:1433")]
  LT["systemd timer<br/>every 30 minutes"] --> LS
  LS --> LK[/"AES-256 encrypted backups"/]
```

Azure, the live demo (free tier):

```mermaid
flowchart LR
  AB["Browser"] -->|"HTTPS only, TLS 1.2+"| AA["App Service F1 (Linux)<br/>Python 3.13, Gunicorn<br/>East US 2"]
  AA -->|"TLS, certificate verified,<br/>firewall: app addresses only"| AS[("Azure SQL Database<br/>free offer, serverless<br/>Central US")]
  AS --> AK[/"Azure automatic backups<br/>7-day point-in-time restore"/]
```

| | Local | Azure |
|---|---|---|
| Web | Django development server over HTTP on loopback | App Service F1, Gunicorn, HTTPS only, HSTS, secure cookies, WhiteNoise for static files |
| Database | SQL Server 2025 CU11 in rootless Podman, `127.0.0.1:1433` | Azure SQL Database, General Purpose serverless, free offer |
| Database TLS | Forced TLS 1.2 or 1.3; the client trusts the container's self-signed certificate | Server certificate verified on every connection |
| Encryption at rest | Backups AES-256; TDE built but not yet on | Transparent data encryption on by default (checked: enabled) |
| Backups | Systemd timer, full and log backups, point-in-time restore script | Azure automatic backups; no restore run on Azure |
| Secrets | `.env`, mode 600, not in Git | App Service application settings; `.env.azure` on my computer, not in Git |
| Cost | $0 | $0 |

**Settings modules** (`app/config/settings/`): `local`, `validation_local` (refuses any database other than
`db_lab2_test`), `migration_local`, `migration`, `base` (HTTPS redirect, HSTS, secure cookies, verified
database TLS) and `azure`.

**Free-tier limits I accepted:** the first request after a pause can take up to a minute; App Service F1
allows 60 CPU minutes a day; the database pauses until the next month if it uses its 100,000 vCore-seconds;
the app and database sit in neighboring regions because of quota, which adds about 30 ms per call; audit
rows behind App Service record the proxy's address, not the workstation's.

## 3.6 Data flows and protection

| Flow | Protection | Remaining gap |
|---|---|---|
| Browser to app | Loopback only locally; HTTPS, HSTS and secure cookies on Azure | Local traffic is plain HTTP |
| App to database | TLS 1.2 or 1.3 forced by the server; one contained user per role; `EXECUTE` only | Local clients do not verify the container's certificate |
| Data at rest | Azure: TDE. Local: loopback database, file permissions, TDE built | TDE not yet on for local `db_lab2` |
| Backups | AES-256, certificate in a separate folder | Same computer holds backups, keys and `.env` |
| Exports and printouts | Audited as `Export` when produced | Not controlled after they leave the system |
| Secrets | Environment variables and App Service settings | `.env` readable by anyone with the computer |

## 3.7 Technology choices

| Item | Choice | Reason |
|---|---|---|
| Database | SQL Server 2025 CU11 (pinned image) | Lab requirement; temporal and ledger tables built in; a moving tag can change under me |
| Container | Rootless Podman, `sqlservr` as entrypoint | Clean stop under rootless Podman |
| Language | Python 3.13 | A reported driver gap on App Service's 3.14 image; 3.13 works on Azure |
| Framework | Django 6.1.4 | Supported by `mssql-django` 2.0 |
| Driver | `pyodbc` with ODBC Driver 18 (`mssql-python` as fallback) | Both passed the same checks |
| Staff user key | `int` | Django 6 defaults to bigint, which would not match the T-SQL foreign keys |
| Static files | WhiteNoise | No separate file server on the free tier |
| Secrets on Azure | App Service settings, not Key Vault | Key Vault is metered; the goal was zero cost. Key Vault references are the next step for a real practice |

## 3.8 Repository layout

| Path | Contents |
|---|---|
| `app/` | Django project: `accounts`, `patients`, `clinical`, `reports`; pinned `requirements.txt` |
| `app/tests/` | Checks against real role users (`check_*.py`) and isolated SQLite tests (`*_test.py`) |
| `database/` | Numbered T-SQL scripts, server configuration and T-SQL test suites |
| `scripts/` | Setup, backup and restore, encryption, synthetic data, Azure build |
| `docs/` | Design, decisions, feature contracts, user guides, operations and course deliverables |
| `compose.yaml` | The local SQL Server container |

## 3.9 Questions Prof. Enke might ask

- **Why one database user per role?** If a view has a bug, the database still refuses a procedure the role has
  no grant for.
- **Why Django and not a stored-procedure-only application?** The sign-in, authenticator and lockout libraries
  are mature and well reviewed. I kept my own code to role checks, audit hooks and pages.
- **Why not Key Vault on Azure?** Cost. App Service encrypts its settings at rest and shows them only to
  people with access to the app.
- **What happens if the web server is taken over?** The attacker holds every role's database password. The
  database still limits each connection to `EXECUTE` on granted procedures, and the audit ledger still
  cannot be edited. The risk register lists this ([document 5](05-security-and-test-evidence.md#52-risk-register)).
