# Architecture and data flow

Local deployment as it runs today. Thick arrows carry patient data (ePHI).

```mermaid
flowchart LR
  subgraph PC["Fedora desktop (loopback only)"]
    B["Staff browser"]
    subgraph D["Django app :8000"]
      A["Sign-in, MFA, lockout,<br/>session lock"]
      V["Role-checked views"]
    end
    subgraph S["SQL Server 2025 container :1433"]
      W[("web: accounts,<br/>sessions")]
      P["api / rpt procedures"]
      C[("clinical + history")]
      L[("audit ledger")]
    end
    BK[/"Encrypted backups<br/>~/db-lab-2-backups"/]
    K[/"Certificate ~/db-lab-2-keys<br/>and .env"/]
    T["systemd timer<br/>every 30 min"]
  end
  O["Printed record,<br/>billing CSV"]

  B ==>|"HTTP, loopback"| V
  B -->|"password, TOTP"| A
  A -->|"web_app, TLS"| W
  A -->|"sign-in events"| L
  V ==>|"one database user per role,<br/>TLS, EXECUTE only"| P
  P ==> C
  P ==> L
  T --> S
  S ==> BK
  K -.->|"opens"| BK
  V ==>|"export, download"| O
```

| Flow | Protection | Gap |
|---|---|---|
| Browser to app | Loopback only | Plain HTTP locally. The non-local settings redirect to HTTPS and send HSTS |
| App to database | TLS, one contained user per role | The server also accepts unencrypted connections |
| Data at rest | Loopback database, file permissions | Database files not encrypted |
| Backups | AES-256, certificate stored in a separate folder | Same computer |
| Exports and printouts | Audited when produced | Not controlled afterwards |

**Planned Azure deployment (not built):** the app on App Service with HTTPS only, the database on Azure SQL
(encrypted at rest and with automatic backups by default), and secrets in App Service settings.

**Enke might ask why there is one database user per role.** If a view has a bug, the database still refuses
a procedure the role has no grant for.
