# ADR 0001: application stack

**Status:** accepted by Kayden, Dec 9, 2026. No answer from Prof. Enke on stack constraints is recorded.
Azure deployment was built Dec 11, 2026 ([as built](../azure-deployment.md)).

## Decision

Django on Microsoft SQL Server (Azure SQL Database free offer and App Service for Linux),
with a local SQL Server 2025 container under Podman as the fallback. The comparison of
alternatives is in the Sprint 0 stack research.

## Updates from the environment spike (Dec 2, 2026)

| Item | Choice | Reason |
|---|---|---|
| Local image | `mssql/server:2025-CU11-ubuntu-22.04`, pinned (replaces the RHEL `2025-latest` image named in the research) | A moving tag can change under us; recent builds have an intermittent startup crash (mssql-docker #974, fix announced for CU12) |
| Container entrypoint | `sqlservr` directly | Clean stop under rootless Podman (mssql-docker #975) |
| Python | 3.13 | A user-filed report (Oryx #2920) says App Service's 3.14 image lacks ODBC Driver 18; 3.13 on App Service is not yet verified |
| Django | 6.1.x (research cited 6.0) | Current release, supported by mssql-django 2.0 |
| Driver | pyodbc + ODBC Driver 18; `mssql-python` as fallback | Both passed the same checks locally; mssql-python ships its own driver |
| StaffUser key | `int` (`AutoField` on the accounts app) | Django 6 defaults to bigint, which wouldn't match the T-SQL foreign keys |

## Not yet verified

Azure SQL Database, App Service (including which driver its image carries), and the MacBook container.
