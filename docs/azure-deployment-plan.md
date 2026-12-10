# DB Lab 2 Azure deployment plan

Research as of December 10, 2026. DB Lab 2 uses Django 6.1.4 and SQL Server 2025 CU11
locally. It is designed to support HIPAA Security Rule safeguards. Use synthetic data only.

## Recommendation and evidence

Use **Azure SQL Database General Purpose serverless with the free offer and the monthly
hard pause**, paired with **Linux App Service F1 and Python 3.13**, for an intermittent
synthetic trial. Use **SQL Database Basic and Linux App Service B1** for a scheduled rehearsal
if Kayden approves spending and a Basic-tier performance check passes. Keep the Fedora/Podman
installation ready for the class demo until the Azure role and recovery checks pass. Build a
fresh Azure schema and seed it. There is no need to move the local database or its audit history
for this trial. The stack ADR records Kayden's approval of the direction and leaves Enke's
stack constraints unconfirmed. [Stack ADR](adr/0001-stack.md) · [Test log](test-log.md)

This plan was researched from `0a702b5`, one README commit ahead of local `main` and
`origin/main` at `67b9e04`. The gitignored `docs/project/` requirements, design, status log
and Sprint 0 Definition of Done were absent from this worktree. The README records requirements
approval on December 6, while the database README and test-log header still say pending.
Requirements sign-off was not independently verified. The December 9 findings describe an
earlier snapshot. Later test entries record the form-save fix and a local backup test.
Kayden's role-based browser acceptance and timed recovery acceptance are separate and
remain open in the reviewed evidence. [Repository README](../README.md) ·
[Database README](../database/README.md) · [December 9 findings](findings-2026-12-09.md)

### Database options

| Target | Fit and trade-offs |
| --- | --- |
| **SQL Database free offer** | The free offer is a General Purpose serverless configuration with 100,000 vCore-seconds per database each month (about 27.8 vCore-hours), 32 GB data and 32 GB backups, for up to 10 databases per eligible subscription. Ledger, temporal and contained runtime users fit the single-database model. Choose monthly `AutoPause` so quota exhaustion suspends access until the next calendar month. The hard-pause offer limits PITR to seven days and uses locally redundant backups, with no long-term retention or failover group. A PITR target must be paid. The free amount carries no SLA. |
| **SQL Database, paid serverless** | Same database contract and managed encryption. General Purpose can idle-pause and bill storage while paused. While online, CPU and memory determine per-second compute charges subject to a minimum. Open sessions can prevent pausing, and the first connection may return 40613 while compute resumes. Test cold login and warm timings. Retry bounded connection opens before sending a request to SQL. Retrying a write after execution may duplicate the write or its audit event. Paid serverless can use geo-redundant backups and longer PITR subject to tier limits. |
| **SQL Database Basic (paid provisioned DTU)** | Same database contract, fixed pricing and no serverless resume wait. Basic provides 5 DTUs, a 2 GB database cap and up to seven days of PITR. Measure seed, ledger and temporal growth and run the report/search timings. Move up a tier only if the measured workload calls for it. |
| **SQL Server 2025 on an Azure VM** | Closest engine match. On a suitably licensed and sized 2025 instance, the numbered database SQL can follow its local order, including contained authentication, and local native backups can be adapted to off-VM storage. Developer licensing limits use to development and testing. The team owns SQL/OS patching, firewall, cert provisioning and forced TLS, TDE and key recovery, and scheduling and validating the full/log chain for the one-hour RPO. VM compute, disks, backups and any SQL license add cost. Local Podman and loopback wrappers still need adaptation if operated from outside the VM. |
| **Azure SQL Managed Instance** | Supports ledger, temporal, contained users, managed TDE and PITR, plus instance features such as SQL Agent and cross-database SQL that this repo does not require. Choose level 160 or higher and verify update policy (2025 if engine-format alignment is needed). Instance setup, Agent and Blob copy-only backup differ from local `sa`/disk workflows. Managed instance needs a delegated subnet and more network setup. Its separate free trial offers 720 vCore-hours/month for 12 months where eligible, with local backup redundancy and up to seven days' retention. Paid instance capacity and supporting network resources are excessive for this workload. |

[SQL platform comparison](https://learn.microsoft.com/en-us/azure/azure-sql/database/features-comparison) ·
[SQL Database free offer and FAQ](https://learn.microsoft.com/en-us/azure/azure-sql/database/free-tier-faq) ·
[Serverless behavior and billing](https://learn.microsoft.com/en-us/azure/azure-sql/database/serverless-tier-faq) ·
[DTU tiers](https://learn.microsoft.com/en-us/azure/azure-sql/database/service-tiers-dtu) ·
[Managed Instance free offer](https://learn.microsoft.com/en-us/azure/azure-sql/managed-instance/free-offer) ·
[Managed Instance differences](https://learn.microsoft.com/en-us/azure/azure-sql/managed-instance/transact-sql-tsql-differences-sql-server)

### Repository compatibility and script disposition

The numbered SQL uses named schemas and database-scoped roles, tables, views, indexes and
constraints, parameterized stored procedures, transactions, rowversions and JSON. Azure SQL
supports the two append-only ledger tables in `12_audit_tables.sql` and the named
system-versioned history tables in `11_clinical_tables.sql` and `13_app_tables.sql`, including
`FOR SYSTEM_TIME` in the clinical and report procedures. Create an ordinary database with
table-level ledger. Enabling database-wide ledger would also affect Django and clinical tables.
`34_api_practice_settings.sql` uses `GENERATE_SERIES`, which requires compatibility level
160 or higher, and `ISJSON(@Settings, OBJECT)`, a SQL Server 2022-era feature
supported by Azure SQL Database. Verify both on the target. New Azure SQL databases default
to 170 per Microsoft, matching SQL Server 2025's default. The procedure and grant scripts
need a live test on the selected SKU. [Ledger limits](https://learn.microsoft.com/en-us/sql/relational-databases/security/ledger/ledger-limits) ·
[Temporal tables](https://learn.microsoft.com/en-us/sql/relational-databases/tables/creating-a-system-versioned-temporal-table) ·
[Compatibility levels](https://learn.microsoft.com/en-us/sql/t-sql/statements/alter-database-transact-sql-compatibility-level) ·
[GENERATE_SERIES](https://learn.microsoft.com/en-us/sql/t-sql/functions/generate-series-transact-sql) ·
[ISJSON](https://learn.microsoft.com/en-us/sql/t-sql/functions/isjson-transact-sql)

| File | Azure SQL Database disposition |
| --- | --- |
| `00_server_local.sql` | Skip. The logical server has no local `sa`/instance `sp_configure` step for contained authentication. |
| `01_database.sql` | Skip. Create the database through Azure CLI. Connect directly to it for the next scripts. |
| `02_schemas.sql` | Use unchanged as database admin. Preserve dbo-owned schemas and ownership chaining. |
| `03_principals.sql` | Use unchanged for contained SQL-auth users when Entra-only mode is off. Run in the application database and pass variables via environment. Rerunning resets the passwords, so use the same credential versions or coordinate rotation. An Entra serving rollout would need a separate principal bootstrap replacing password users with individually mapped external principals and retaining the role and `web` grants. |
| `10_ref_tables.sql`, `11_clinical_tables.sql`, `12_audit_tables.sql`, `13_app_tables.sql` | Use unchanged after the Django migration and staff seed, so SQL foreign keys can reference the Django `int` staff PK. Verify ledger and temporal metadata and integrity tests. |
| `20_views.sql` | Use unchanged for internal views. |
| `30_api_security.sql`, `31_api_patient.sql`, `32_api_encounter.sql`, `33_api_clinical.sql`, `34_api_practice_settings.sql`, `35_api_amend_worklist.sql`, `36_api_intake_flags.sql`, `40_rpt_reports.sql` | Use unchanged at verified compatibility. Maintain `@ActingUserId`, bound parameters, autocommit, result-set order and audit behavior. |
| `50_grants.sql`, `51_grants_intake_flags.sql`, `52_grants_amend_worklist.sql` | Use unchanged. Keep the object-level role matrix. |
| `60_seed_reference.sql`, `61_seed_synthetic.sql` | Use unchanged. Reference seed is required. Include the synthetic patient seed for role and timing checks. |
| `scripts/setup_local.sh`, `scripts/lib.sh` | Keep local. Create a separate Azure runner. The local wrapper enforces local database names, starts the container, runs `00` and `01` as `sa`, sources `.env`, trusts a self-signed certificate via `-C` and uses local Django settings. Azure runner needs the reviewed database name, encrypted and verified connections and explicit migration/serving separation. |
| `scripts/restore_drill.sh` | Keep local. Replace its Azure equivalent with managed PITR. Its local key exports, `BACKUP/RESTORE ... TO/FROM DISK`, `VERIFYONLY` and systemd schedule have no Azure SQL Database equivalent to run as written. On MI, user-initiated native backup is copy-only to Blob and is subject to TDE restrictions. |
| `scripts/start_sql.sh`, `scripts/verify_empty_server.sh`, `scripts/make_env.py`, `scripts/spike/`, `compose.yaml` | Keep these local. Use Azure resource provisioning, an isolated Azure clean-build/repeat-build check, Key Vault and the Azure App Service runtime probe for their cloud counterparts. `scripts/gen_synthetic.py` remains an offline generator. |
| `database/tests/t*.sql`, `app/tests/check_*.py` | Keep test logic. Adapt the harness and Azure validation settings to target a disposable database explicitly, with deploy/test-only readers and database-admin impersonation for the SQL scripts. Run both SQL checks and actual application aliases. Tests append permanent ledger rows. |

The seven `rt_*` users get object-level `EXECUTE` through the matching database roles and
connect directly to the database. Server logins in `master` are unnecessary for these
contained users. `web_app` has DML on `web` for Django accounts, MFA, lockout and sessions
and narrowly scoped procedure permissions for authentication and staff operations. It has
no clinical table DML. `deploy` is database owner for migrations and DDL and belongs only
in a short-lived operator environment. Staff UI System Admin is a role with no patient access.
Verify allowed and denied paths through the real aliases. A granted procedure must check the
active actor and role, refuse a caller transaction, produce its expected result sets and
commit audited reads before returning them. For example, an allowed Front Desk search should
return its existing patient-search result shape and audit the access. A Practice Manager
request to that ungranted procedure fails at the permission boundary. The application and
procedure-level denial paths have their own audit checks. Direct clinical/history/audit
table reads by runtime users must fail, and audit ledger UPDATE and DELETE must fail even as
dbo. [SQL access and tests](../database/README.md)

### Encryption, backups and recovery

- **NFR-08.** Azure enables service-managed TDE on new SQL databases and encrypts the database,
  transaction log and backups at rest. Verify it on the source and restored target. Protect and
  retain the Django key, which protects MFA and sessions, and restore the matching key version
  with the database. Define access, retention and recovery for the vault, exported reports and
  any additional storage separately. Decide whether the course requires a customer-managed key
  or separate copies of ledger digests. TDE and Key Vault app secrets are separate controls.
  [Azure SQL TDE](https://learn.microsoft.com/en-us/azure/azure-sql/database/transparent-data-encryption-tde-overview)
- **NFR-09.** Azure SQL uses TLS with a minimum of 1.2 by default. Explicitly set and verify
  the minimum. Keep `Encrypt=yes;TrustServerCertificate=no` and the Azure SQL FQDN in ODBC.
  Verify the SQL session and certificate behavior and the browser path separately. Enforce
  App Service HTTPS-only, TLS 1.2 or higher at the app and SCM endpoints, Django secure cookies,
  redirects and HSTS. If the requirement includes the App Service front end to worker hop,
  validate the App Service end-to-end TLS option and tier before claiming that coverage.
  [SQL connectivity settings](https://learn.microsoft.com/en-us/azure/azure-sql/database/connectivity-settings) ·
  [App Service TLS settings](https://learn.microsoft.com/en-us/azure/app-service/overview-tls)
- **US-28 and recovery targets.** Azure takes full and differential backups and log backups
  approximately every ten minutes. That cadence supports a one-hour RPO for a healthy,
  same-region PITR path. Prove it and the four-hour RTO with a timed restore, real sign-in and
  ledger and history checks. The first restorable point can lag initial provisioning. Paid
  General Purpose normally defaults to seven days and supports up to 35 days of PITR.
  Basic and the hard-pause free configuration are capped at seven days. Azure manages the
  backup files and keys. For a region-wide loss, locally redundant backups provide no
  geo-restore. Geo-redundant backup on a paid tier improves regional recovery coverage, but
  asynchronous replication and restore time have separate RPO/RTO. If the one-hour/four-hour
  targets include region loss, separately test and budget a paid cross-region solution,
  including failover configuration, app redeploy and secret availability. PITR retention
  is a separate decision from six-year audit retention (NFR-07). Keep the ledger history
  and consider independent digests and long-term retention before treating Azure as the
  system of record. [Azure backups](https://learn.microsoft.com/en-us/azure/azure-sql/database/automated-backups-overview) ·
  [Disaster recovery options](https://learn.microsoft.com/en-us/azure/azure-sql/database/business-continuity-high-availability-disaster-recover-hadr-overview) ·
  [Ledger digests](https://learn.microsoft.com/en-us/sql/relational-databases/security/ledger/ledger-digest-management)

### App Service and monthly costs

Use the managed Linux Python 3.13 stack, `pyodbc` and registered **ODBC Driver 18 for SQL
Server**. An Oryx report observed Drivers 17 and 18 on the tested 3.13 image and missing SQL
drivers on a particular 3.14 image. That report is evidence about those images. Gate deployment
on `odbcinst -q -d`, `pyodbc.drivers()` and a verified TLS connection on the actual 3.13
worker. If 18 is missing, use a pinned Linux container built with Microsoft's signed package
repository for its distro and install `msodbcsql18` and unixODBC at build time. Requote the
hosting and registry cost for that path. The already pinned `mssql-python` is another candidate
after running the whole alias, result-set, TLS and audit suite. [Oryx image report](https://github.com/microsoft/oryx/issues/2920) ·
[Microsoft ODBC Linux installation](https://learn.microsoft.com/en-us/sql/connect/odbc/linux-mac/installing-the-microsoft-odbc-driver-for-sql-server) ·
[App Service Python configuration](https://learn.microsoft.com/en-us/azure/app-service/configure-language-python)

Use one worker initially, with Gunicorn binding port 8000. Serve collected, fingerprinted
assets with WhiteNoise. Pass the exact App Service hostname and HTTPS origin to Django.
Trust the platform scheme header only after checking that the App Service edge overwrites
the client-supplied value and no other path reaches Gunicorn. Verify both ordinary and spoofed
scheme headers at the edge. The existing server-side staff lockout stays in SQL. The per-process
allauth rate limiter needs shared state before adding workers or instances. Keep request bodies,
search terms, credentials and raw SQL errors out of logs.

Use a system-assigned app identity to read Key Vault references for the eight serving database
passwords and the Django key. This preserves the existing SQL role boundary while avoiding
literal app-setting values. SQL managed identity is feasible with ODBC Driver 18 and
`mssql-django` using `ActiveDirectoryMsi`. To preserve the same enforcement with passwordless SQL,
map distinct identities to `web_app` and the seven runtime permission sets, with a separate
deployment/admin principal. For example, use eight user-assigned identities, select each by
client ID and verify its SQL principal and connection pooling isolation. A single app identity
given the union of all eight grants would collapse the role boundary. The app process still
has access to all of its assigned identities or secrets, so a compromised worker is in scope
for this design review. [Key Vault references](https://learn.microsoft.com/en-us/azure/app-service/app-service-key-vault-references) ·
[mssql-django Entra authentication](https://learn.microsoft.com/en-us/sql/connect/python/mssql-django/microsoft-entra-authentication)

For the low-cost trial use the SQL public endpoint with only the app's current egress IPs
and a temporary operator IP. Disable the blanket Azure-services rule. App Service egress
IPs are shared and can change. After scaling or re-creating the app, repeat the verification.
Restrict app and SCM ingress to approved IPs. If Kayden requires private connectivity, use
B1 or higher with outbound VNet integration, a separate Azure SQL private-endpoint subnet,
Private DNS for `privatelink.database.windows.net`, and disable SQL public network access
after verifying name resolution and connectivity from the app and the operator path. Budget
for endpoint and DNS charges and decide where operators connect from. [App Service outbound IPs](https://learn.microsoft.com/en-us/azure/app-service/overview-inbound-outbound-ips) ·
[App Service access restrictions](https://learn.microsoft.com/en-us/azure/app-service/app-service-ip-restrictions) ·
[Azure SQL Private Link](https://learn.microsoft.com/en-us/azure/azure-sql/database/private-endpoint-overview)

| Configuration | Indicative monthly USD before credits |
| --- | --- |
| F1 Linux + hard-pause free SQL | **\$0 for app and database** within quotas, plus metered Standard Key Vault secret operations, ordinarily pennies for this demo. F1 shares compute, allows 60 CPU minutes/day and has no Always On. Use the included Azure hostname and TLS cert. Both layers can be cold. |
| F1 Linux + Basic SQL | **About \$4.90** plus vault and any excess backup/egress charges. Keeps the database awake while the app retains F1 limits. |
| B1 Linux + hard-pause free SQL | **About \$13.14** plus vault operations. Allows App Service Always On but leaves the SQL cold-start and monthly quota risks. |
| B1 Linux + Basic SQL | **About \$18.04** plus vault, any excess backup/egress and the temporary restore database. Verify Basic throughput. B1 is billed while allocated, including when only the web app is stopped. |

These are illustrative US public prices, subject to subscription, region and metered extras.
Check Cost Management, the chosen region's calculator price and the remaining credits before
creating resources. The regular Azure for Students offer advertises \$100 in credits. Students
Starter cannot use the SQL Database free offer. Check tenant policy, permitted regions, F1/B1
capacity, Python stack, SQL SKU/free eligibility and the right to assign vault roles. A region
listed by a provider can still be blocked for a student subscription. If either F1 or the free
SQL offer is unavailable, stop and choose the paid path explicitly or demo locally.
[Linux App Service pricing](https://azure.microsoft.com/en-us/pricing/details/app-service/linux/) ·
[Single-database pricing](https://azure.microsoft.com/en-us/pricing/details/azure-sql-database/single/) ·
[Key Vault pricing](https://azure.microsoft.com/en-us/pricing/details/key-vault/) ·
[Student offer](https://azure.microsoft.com/en-us/free/students/) ·
[SQL free-offer eligibility](https://learn.microsoft.com/en-us/azure/azure-sql/database/free-tier-faq)

## Operator runbook

Kayden runs these steps after approving each Azure change. Use Bash in a dedicated shell
on the supported Fedora workstation with a current Azure CLI, **Go** `sqlcmd`, ODBC Driver
18, Python 3.13 and the repo virtualenv. Run from the repository root on the approved
implementation commit after the local checks below. Confirm the CLI is signed into the
right tenant and has the resource and role-assignment permissions. Output only metadata
and test results. Keep shell tracing and CLI debug off. Prices describe incremental charges
and exclude charges already accruing on existing resources. Register `Microsoft.Sql`,
`Microsoft.Web` and `Microsoft.KeyVault` if needed and approved.

### 1. Select subscription, region and tier · free

```bash
set -euo pipefail
set +x
read -rp 'Azure subscription ID: ' SUB
read -rp 'Azure region (CLI name): ' REGION
read -rp 'Six unique lowercase letters or digits: ' RUN_ID
read -rp 'Public IPv4 of this workstation: ' OPERATOR_IP
read -rp 'App plan (F1 or B1): ' APP_SKU
read -rp 'Database (free or basic): ' DB_TIER
[[ "$RUN_ID" =~ ^[a-z0-9]{6}$ && "$REGION" =~ ^[a-z0-9]+$ ]]
[[ "$OPERATOR_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ && "$OPERATOR_IP" != 0.0.0.0 ]]
[[ "$APP_SKU" == F1 || "$APP_SKU" == B1 ]]
[[ "$DB_TIER" == free || "$DB_TIER" == basic ]]
az account set --subscription "$SUB"
az account show --query '{subscription:id,tenant:tenantId,state:state}' -o table
[[ "$(az account show --query id -o tsv)" == "$SUB" ]]
az appservice list-locations --sku "$APP_SKU" --linux-workers-enabled -o table
az webapp list-runtimes --os-type linux --runtime python -o table
az sql db list-editions --location "$REGION" -a -o table
for provider in Microsoft.Sql Microsoft.Web Microsoft.KeyVault; do
  az provider show --namespace "$provider" --query registrationState -o tsv
done
ROOT="$(git rev-parse --show-toplevel)"
RG="db-lab-2-rg-$RUN_ID"
SERVER="db-lab-2-sql-$RUN_ID"
DB_NAME="db-lab-2-demo-$RUN_ID"
PLAN="db-lab-2-plan-$RUN_ID"
APP="db-lab-2-web-$RUN_ID"
VAULT="db-lab-2-kv-$RUN_ID"
RESTORE="db-lab-2-restore-$RUN_ID"
[[ "$(az group exists -n "$RG")" == false ]]
```

Verify the selected tenant, active subscription, approvals and allowed region. The listings
check stack and SKU advertisements. Confirm the offer, quota, subscription policy and
credits in the portal separately. Use a new suffix for a new trial. Provider-generated
IDs and built-in roles have Azure-assigned names.

### 2. Create the group and SQL logical server · free

Bootstrap with the signed-in Entra user's display name and object ID. Create the logical
server in Entra-only mode so Azure generates the unused SQL server-admin credential.
Then explicitly enable mixed authentication for the contained users. An Azure SQL
Security Manager or equivalent grant is required for the authentication-mode change.
If tenant policy forbids the change, stop and use the local fallback or plan the distinct
Entra principals first.

```bash
ADMIN_ID="$(az ad signed-in-user show --query id -o tsv)"
ADMIN_NAME="$(az ad signed-in-user show --query displayName -o tsv)"
az group create -n "$RG" -l "$REGION" --tags project=db-lab-2 -o none
az group show -n "$RG" --query '{name:name,location:location}' -o table
az sql server create -g "$RG" -n "$SERVER" -l "$REGION" \
  --enable-ad-only-auth --external-admin-principal-type User \
  --external-admin-name "$ADMIN_NAME" --external-admin-sid "$ADMIN_ID" \
  --enable-public-network true --minimal-tls-version 1.2 -o none
az sql server show -g "$RG" -n "$SERVER" \
  --query '{fqdn:fullyQualifiedDomainName,tls:minimalTlsVersion,network:publicNetworkAccess}' -o table
az sql server ad-only-auth disable -g "$RG" -n "$SERVER" -o none
az sql server ad-only-auth get -g "$RG" -n "$SERVER" -o table
az sql server conn-policy update -g "$RG" -s "$SERVER" --connection-type Proxy -o none
az sql server conn-policy show -g "$RG" -s "$SERVER" -o table
az sql server firewall-rule create -g "$RG" -s "$SERVER" -n db-lab-2-operator \
  --start-ip-address "$OPERATOR_IP" --end-ip-address "$OPERATOR_IP" -o none
az sql server firewall-rule list -g "$RG" -s "$SERVER" -o table
DB_HOST="$(az sql server show -g "$RG" -n "$SERVER" --query fullyQualifiedDomainName -o tsv)"
export DB_HOST DB_NAME DB_PORT=1433
```

Expect TLS 1.2, Entra-only disabled, connection type Proxy (TCP 1433), and only the
operator's IP on the SQL firewall. Reject any rule with `0.0.0.0` at both ends.
[SQL server CLI](https://learn.microsoft.com/en-us/cli/azure/sql/server) ·
[Entra-generated server admin](https://learn.microsoft.com/en-us/azure/azure-sql/database/authentication-azure-ad-only-authentication)

### 3. Create the database · free (hard pause) or creates cost (Basic)

```bash
if [[ "$DB_TIER" == free ]]; then
  az sql db create -g "$RG" -s "$SERVER" -n "$DB_NAME" \
    -e GeneralPurpose -f Gen5 -c 2 --compute-model Serverless \
    --use-free-limit true --free-limit-exhaustion-behavior AutoPause \
    --max-size 32GB --backup-storage-redundancy Local -o none
else
  az sql db create -g "$RG" -s "$SERVER" -n "$DB_NAME" \
    --service-objective Basic --max-size 2GB --backup-storage-redundancy Geo -o none
fi
az sql db show -g "$RG" -s "$SERVER" -n "$DB_NAME" \
  --query '{status:status,sku:sku.name,free:useFreeLimit,exhaustion:freeLimitExhaustionBehavior,backup:currentBackupStorageRedundancy,earliestRestore:earliestRestoreDate}' -o table
az sql db tde show -g "$RG" -s "$SERVER" -n "$DB_NAME" --query status -o tsv
az sql db str-policy show -g "$RG" -s "$SERVER" -n "$DB_NAME" --query retentionDays -o tsv
```

Expect the selected SKU and backup policy, TDE enabled, and seven days' retention.
On the free path verify both the free limit and `AutoPause` on the database Overview and
Compute + storage pages if the installed CLI omits those response fields. Do not proceed
with a billable SKU selected by mistake. [SQL database CLI](https://learn.microsoft.com/en-us/cli/azure/sql/db)

### 4. Create web app and restrict network access · free on F1 or creates cost on B1

```bash
az appservice plan create -g "$RG" -n "$PLAN" -l "$REGION" --is-linux --sku "$APP_SKU" -o none
az appservice plan show -g "$RG" -n "$PLAN" --query '{sku:sku.name,linux:reserved}' -o table
az webapp create -g "$RG" -p "$PLAN" -n "$APP" --runtime 'PYTHON:3.13' -o none
az webapp update -g "$RG" -n "$APP" --https-only true --basic-auth Disabled -o none
az webapp config set -g "$RG" -n "$APP" --min-tls-version 1.2 --scm-min-tls-version 1.2 -o none
if [[ "$APP_SKU" == B1 ]]; then
  az webapp config set -g "$RG" -n "$APP" --always-on true -o none
fi
az webapp config access-restriction add -g "$RG" -n "$APP" \
  --rule-name db-lab-2-operator --priority 100 --action Allow --ip-address "$OPERATOR_IP/32" -o none
az webapp config access-restriction set -g "$RG" -n "$APP" \
  --default-action Deny --use-same-restrictions-for-scm-site true -o none
az webapp config access-restriction show -g "$RG" -n "$APP" \
  --query '{default:ipSecurityRestrictionsDefaultAction,scmShares:scmIpSecurityRestrictionsUseMain,rules:ipSecurityRestrictions[].name}' -o json
az webapp show -g "$RG" -n "$APP" --query '{https:httpsOnly,host:defaultHostName}' -o table
az webapp config show -g "$RG" -n "$APP" \
  --query '{stack:linuxFxVersion,tls:minTlsVersion,scmTls:scmMinTlsVersion,on:alwaysOn}' -o table
HOSTNAME_AZ="$(az webapp show -g "$RG" -n "$APP" --query defaultHostName -o tsv)"
OUTBOUND="$(az webapp show -g "$RG" -n "$APP" --query outboundIpAddresses -o tsv)"
[[ "$OUTBOUND" =~ ^[0-9.,]+$ ]]
IFS=, read -ra APP_IPS <<< "$OUTBOUND"
for index in "${!APP_IPS[@]}"; do
  ip="${APP_IPS[$index]}"
  [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ && "$ip" != 0.0.0.0 ]]
  az sql server firewall-rule create -g "$RG" -s "$SERVER" -n "db-lab-2-app-$index" \
    --start-ip-address "$ip" --end-ip-address "$ip" -o none
done
az sql server firewall-rule list -g "$RG" -s "$SERVER" -o table
```

Verify both app and SCM restrictions and the runtime. The SQL list must contain the
operator IP and exactly the current app egress set. An authorized reviewer on a
different IP needs a separately approved app ingress rule. To keep SCM limited to the
operator when adding reviewer IPs, first give SCM a separate operator-only rule and
default deny. [App Service CLI](https://learn.microsoft.com/en-us/cli/azure/webapp) ·
[App Service deployment authentication](https://learn.microsoft.com/en-us/azure/app-service/configure-basic-auth-disable)

### 5. Create the vault, identity and secret versions · creates cost (metered vault operations)

```bash
az keyvault create -g "$RG" -n "$VAULT" -l "$REGION" --sku standard \
  --enable-rbac-authorization true --enable-purge-protection true --retention-days 7 -o none
VAULT_ID="$(az keyvault show -g "$RG" -n "$VAULT" --query id -o tsv)"
VAULT_URI="$(az keyvault show -g "$RG" -n "$VAULT" --query properties.vaultUri -o tsv)"
APP_IDENTITY="$(az webapp identity assign -g "$RG" -n "$APP" --query principalId -o tsv)"
az role assignment create --scope "$VAULT_ID" --assignee-object-id "$ADMIN_ID" \
  --assignee-principal-type User --role 'Key Vault Secrets Officer' -o none
az role assignment create --scope "$VAULT_ID" --assignee-object-id "$APP_IDENTITY" \
  --assignee-principal-type ServicePrincipal --role 'Key Vault Secrets User' -o none
az role assignment list --scope "$VAULT_ID" \
  --query '[].{id:principalId,role:roleDefinitionName}' -o table
az keyvault secret list --vault-name "$VAULT" --query '[].name' -o tsv

SERVING_KEYS=(
  DJANGO_SECRET_KEY DB_WEB_APP_PASSWORD DB_RT_PROVIDER_PASSWORD DB_RT_NURSE_PASSWORD
  DB_RT_MA_PASSWORD DB_RT_FRONTDESK_PASSWORD DB_RT_BILLING_PASSWORD
  DB_RT_MANAGER_PASSWORD DB_RT_SYSADMIN_PASSWORD
)
secret_name() {
  printf 'db-lab-2-%s' "$(printf %s "$1" | tr '[:upper:]_' '[:lower:]-')"
}
for key in "${SERVING_KEYS[@]}"; do
  random_value="$(openssl rand -hex 32)"
  export "$key=Aa1_$random_value"
  printf %s "${!key}" | az keyvault secret set --vault-name "$VAULT" \
    --name "$(secret_name "$key")" --file /dev/stdin --encoding utf-8 -o none
done
unset random_value
az keyvault secret list --vault-name "$VAULT" --query '[].{name:name,enabled:attributes.enabled}' -o table
```

Verify nine enabled secrets and the two vault-scoped roles. Allow time for role
propagation before the first secret operation. This loop is for a fresh installation.
After a partial failure in the same shell, finish writing the missing values from the
existing shell variables. For any repeat build load the existing values into a fresh
operator shell using `az keyvault secret show --vault-name "$VAULT" --name "$(secret_name "$key")"
--query value -o tsv` inside a command substitution assigned to that export. Never print
the values or regenerate them on a live database as part of a normal deployment.

### 6. Install schema and seed · free on free SQL within quota or creates cost on Basic

```bash
DB_DEPLOY_PASSWORD="Aa1_$(openssl rand -hex 32)"
export DB_DEPLOY_PASSWORD
sql_admin() {
  sqlcmd -S "tcp:$DB_HOST,1433" -d "$DB_NAME" -N true -b \
    --authentication-method ActiveDirectoryDefault "$@"
}
sql_deploy() {
  SQLCMDPASSWORD="$DB_DEPLOY_PASSWORD" sqlcmd -S "tcp:$DB_HOST,1433" \
    -d "$DB_NAME" -U deploy -N true -b "$@"
}
migration_manage() (
  cd "$ROOT/app"
  DJANGO_SETTINGS_MODULE=config.settings.migration "$ROOT/.venv/bin/python" manage.py "$@"
)
sql_admin -Q "IF (SELECT compatibility_level FROM sys.databases WHERE name = DB_NAME()) < 160 THROW 50000, 'Compatibility level below 160', 1; SELECT compatibility_level FROM sys.databases WHERE name = DB_NAME(); SELECT value, ISJSON(N'{}', OBJECT) AS JsonIsObject FROM GENERATE_SERIES(1,1); SELECT encrypt_option FROM sys.dm_exec_connections WHERE session_id = @@SPID;"
sql_admin -i "$ROOT/database/02_schemas.sql"
sql_admin -i "$ROOT/database/03_principals.sql"
migration_manage migrate --database=deploy
migration_manage seed_staff
migration_manage showmigrations --database=deploy
for file in "$ROOT"/database/[1-6][0-9]_*.sql; do
  sql_deploy -i "$file"
done
sql_admin -Q "SELECT name, ledger_type_desc FROM sys.tables WHERE ledger_type = 3; SELECT name FROM sys.tables WHERE temporal_type = 2; SELECT COUNT(*) AS SyntheticPatients FROM clinical.Patient; SELECT COUNT(*) AS SyntheticEncounters FROM clinical.Encounter;"
migration_manage changepassword itcontract --database=deploy
```

Expect level 160 or higher, `JsonIsObject=1`, encrypted connection, applied migrations,
two append-only ledger tables, 11 system-versioned tables, 1,000 patients and 5,000
encounters after a fresh seed. Ensure Go `sqlcmd` used the intended Entra account.
Bootstrap the fictional System Admin's password at the private prompt, then enroll
MFA at the first login and use Staff Admin to set up the other demo accounts.
Record the operator bootstrap since `changepassword` bypasses the normal staff audit path.
Keep deploy credentials out of all app settings. Terminate the privileged operator
shell when finished, and use the Entra admin to set a fresh deploy password for the next
maintenance window or use separately approved ephemeral deployment access. No
automatic migration runs on worker startup.
[Go sqlcmd authentication](https://learn.microsoft.com/en-us/sql/tools/sqlcmd/sqlcmd-authentication) ·
[sqlcmd encryption options](https://learn.microsoft.com/en-us/sql/tools/sqlcmd/sqlcmd-utility)

### 7. Configure and deploy the app · free configuration (allocated plans still accrue charges)

```bash
settings=(
  'DJANGO_SETTINGS_MODULE=config.settings.azure'
  "DJANGO_ALLOWED_HOST=$HOSTNAME_AZ" "DJANGO_CSRF_ORIGIN=https://$HOSTNAME_AZ"
  "DB_HOST=$DB_HOST" "DB_NAME=$DB_NAME" 'DB_PORT=1433'
  'SCM_DO_BUILD_DURING_DEPLOYMENT=true' 'DISABLE_COLLECTSTATIC=true'
)
for key in "${SERVING_KEYS[@]}"; do
  settings+=("$key=@Microsoft.KeyVault(SecretUri=${VAULT_URI}secrets/$(secret_name "$key"))")
done
az webapp config appsettings set -g "$RG" -n "$APP" --settings "${settings[@]}" -o none
az webapp config appsettings list -g "$RG" -n "$APP" --query '[].name' -o tsv
az webapp config set -g "$RG" -n "$APP" --startup-file \
  'python manage.py collectstatic --noinput && exec gunicorn --bind 0.0.0.0:8000 --workers 1 config.wsgi:application' -o none
az webapp config show -g "$RG" -n "$APP" --query appCommandLine -o tsv
git -C "$ROOT" ls-tree -r --name-only HEAD:app
ARCHIVE_DIR="$(mktemp -d)"
git -C "$ROOT" archive --format=zip --output="$ARCHIVE_DIR/app.zip" HEAD:app
az webapp deploy -g "$RG" -n "$APP" --src-path "$ARCHIVE_DIR/app.zip" --type zip -o none
rm -- "$ARCHIVE_DIR/app.zip"
rmdir -- "$ARCHIVE_DIR"
az webapp log deployment list -g "$RG" -n "$APP" --query '[0].{status:status,complete:complete}' -o json
public_headers() {
  curl -sSI "$@" | awk 'tolower($0) ~ /^(http\/|location:|strict-transport-security:)/'
}
public_headers "http://$HOSTNAME_AZ/"
public_headers "https://$HOSTNAME_AZ/"
public_headers -H 'X-Forwarded-Proto: https' "http://$HOSTNAME_AZ/"
public_headers -H 'X-Forwarded-Proto: http' "https://$HOSTNAME_AZ/"
```

Review the archive manifest before uploading. Verify the latest deployment completed,
the vault references show resolved status in App Service configuration, and neither
`DB_DEPLOY_PASSWORD` nor deployment settings appear on the app. Expect both HTTP
requests to redirect to HTTPS and both HTTPS requests to reach the sign-in flow with
HSTS and no redirect loop. In an authorized App Service SSH session, from the running
app directory with its runtime virtualenv active, run `odbcinst -q -d`,
`python -c 'import pyodbc; print(pyodbc.drivers())'`, and
`python manage.py check --deploy`. Check one static asset returns 200 and secure cookies
are set in a real browser. Compare the worker's SQL connections as operator with
`sys.dm_exec_connections.encrypt_option`; no DMV grant is needed for serving users.
On the disposable deployment, verify `SELECT USER_NAME()` through each of the
eight Django aliases and compare against the configured principal. Use that
database for the automated grant, denial and ledger tests.
[App Service SSH](https://learn.microsoft.com/en-us/azure/app-service-web/app-service-linux-ssh-support)

### 8. Accept the deployment and run PITR · creates cost (restore database)

Kayden signs in as synthetic System Admin, enrolls MFA and verifies Staff Admin works
and patient pages are refused. As Front Desk, save an invented patient's check-in.
As Provider, reopen that chart and save a draft note. As Nurse and Medical Assistant,
verify their permitted rooming workflows. As Billing, run the permitted billing
report/CSV. As Practice Manager, verify the access reports record the search and saves
and security events show a denied application action. Check normal-origin form posts,
denials, logout, ledger append-only behavior and the timeline. Record role, ref,
tenant/region and timestamps without recording identifiers or search terms. Run lesson
checks and performance suites against a separate synthetic deployment with a new suffix.

On a disposable Azure deployment, run the following to make two committed synthetic
marker writes. Record the first reported timestamp as the restore target and the
second as the simulated failure time. Wait for Azure to report a usable earliest
restore point before the target and for the log backup to cover the target.

```bash
sql_admin -Q "CREATE TABLE dbo.AzureDrillMarker (Id int NOT NULL PRIMARY KEY); INSERT dbo.AzureDrillMarker (Id) VALUES (1);"
sql_admin -Q "SELECT CONVERT(varchar(33), SYSUTCDATETIME(), 126) + 'Z' AS RestoreTargetUtc;"
sleep 3
sql_admin -Q "INSERT dbo.AzureDrillMarker (Id) VALUES (2); SELECT CONVERT(varchar(33), SYSUTCDATETIME(), 126) + 'Z' AS SimulatedFailureUtc;"
az sql db show -g "$RG" -s "$SERVER" -n "$DB_NAME" --query earliestRestoreDate -o tsv
```

Use an approved paid Basic target with headroom for the source allocation.
If the service rejects restore from the free source, repeat the drill on a separately
approved paid source. The free tier cannot be the restore destination.

```bash
read -rp 'Restore target UTC, ISO 8601: ' RESTORE_UTC
date -u +%FT%TZ
az sql db restore -g "$RG" -s "$SERVER" -n "$DB_NAME" --dest-name "$RESTORE" \
  --time "$RESTORE_UTC" --service-objective Basic -o none
az sql db show -g "$RG" -s "$SERVER" -n "$RESTORE" --query '{name:name,state:status,sku:sku.name}' -o table
az sql db tde show -g "$RG" -s "$SERVER" -n "$RESTORE" --query status -o tsv
(DB_NAME="$RESTORE"; sql_admin -Q "SELECT DB_NAME() AS RestoreTarget; SELECT Id FROM dbo.AzureDrillMarker ORDER BY Id; SELECT name, ledger_type_desc, temporal_type_desc FROM sys.tables WHERE ledger_type = 3 OR temporal_type = 2;")
date -u +%FT%TZ
```

Confirm the earlier marker is present and the later marker is absent. Check retained
audit entries, history, grants, TDE and an MFA sign-in using the matching Django key
on an isolated app configuration for the restored DB. Measure the difference
between the simulated failure time and the recovered point, and record which
committed rows were lost. Measure from drill start through
working browser sign-in for RTO. Record actual results against one hour and four hours
respectively. Preserve the original and its ledger through any authorized cutover.
A restore reverts database writes after the requested point, so reconcile later rows
and audit evidence before switching. [Azure PITR](https://learn.microsoft.com/en-us/azure/azure-sql/database/recovery-using-backups)

### 9. Close operator access and tear down · free (deleting removes allocated capacity)

```bash
az sql server firewall-rule delete -g "$RG" -s "$SERVER" -n db-lab-2-operator
az sql server firewall-rule list -g "$RG" -s "$SERVER" -o table
unset DB_DEPLOY_PASSWORD DJANGO_SECRET_KEY DB_WEB_APP_PASSWORD DB_RT_PROVIDER_PASSWORD \
  DB_RT_NURSE_PASSWORD DB_RT_MA_PASSWORD DB_RT_FRONTDESK_PASSWORD DB_RT_BILLING_PASSWORD \
  DB_RT_MANAGER_PASSWORD DB_RT_SYSADMIN_PASSWORD
az resource list -g "$RG" --query '[].{name:name,type:type}' -o table
```

Verify the operator SQL rule is gone and the app still works. If keeping the app for
another session, delete only the approved temporary restore database and verify its
name disappears from the list.

```bash
az sql db delete -g "$RG" -s "$SERVER" -n "$RESTORE"
az sql db list -g "$RG" -s "$SERVER" --query '[].name' -o tsv
```

For full teardown, record approved evidence and retention decisions first. Deleting
the dedicated group removes its app, plan, logical server and databases and can remove
the ability to recover them. Only run the following after Kayden checks the inventory
and explicitly authorizes deletion.

```bash
[[ "$RG" == "db-lab-2-rg-$RUN_ID" ]]
az group delete -n "$RG"
az group exists -n "$RG"
az keyvault list-deleted --query "[?name=='$VAULT'].name" -o tsv
```

Expect `false` for the group. The purge-protected vault remains soft-deleted until
retention expires. Check for independently retained backups, externally created
resources or charges in Cost Management. Azure cost reporting can lag resource deletion.

## Implementation order and local gate

1. **Add `app/config/settings/azure.py`.** Inherit `base` and keep all eight aliases.
   Read `DJANGO_ALLOWED_HOST` and `DJANGO_CSRF_ORIGIN` explicitly. Set
   `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")` once the edge
   verification above passes. Make `TrustServerCertificate=no` explicit in the Azure
   aliases, preserve 3,600-second HSTS and secure cookies, and require the Azure
   settings module at launch. Add `STATIC_ROOT` in the writable app tree, `STATIC_URL
   = "/static/"`, WhiteNoise immediately after Django's SecurityMiddleware and a
   compressed manifest staticfiles storage backend. Keep `config.settings.migration`
   for the operator and add a separate Azure validation settings module only if tests
   need combined deploy and serving aliases.
2. **Pin Gunicorn and WhiteNoise in `app/requirements.txt`.** Keep Python 3.13,
   Django and the current backend/driver for the first rollout. Run a clean Linux
   install and `collectstatic`, launch the exact startup command and check asset
   responses and default security headers. Test scheme handling behind a local test
   proxy and verify it again on the actual App Service edge.
3. **Add `scripts/deploy_azure.sh` after the manual rehearsal.** Encode the verified
   bootstrap/build order above, with a named Azure DB, a separate operator migration
   command and app deployment from an audited Git ref. Refuse an unexpected tenant,
   group or target. Test two sequential clean builds against an isolated database
   without rotating serving credentials. Keep deletion and restore separate operator
   actions.
4. **Run the existing local checks first.** On Fedora/Podman, with SQL Server 2025
   CU11, run `./scripts/setup_local.sh db_lab2_test --reset` and
   `./scripts/verify_empty_server.sh` on their authorized disposable targets. Run the
   reports, vitals, note, clinical-list and problem suites listed in the findings and
   test log. Run Django's transport settings tests, `manage.py check --deploy` under
   Azure settings with synthetic environment values, and a Gunicorn/WhiteNoise smoke
   test. Follow the [database README](../database/README.md) for the local tests and
   the [role sign-off table](test-log.md#acceptance-by-hand) for browser acceptance.
   After Azure provisioning repeat the disposable SQL/Django contract and timing
   suite there and run the role and recovery steps above.
5. **Keep CI optional.** Add dependency, local SQL and deployment package checks
   once the manual path is stable. If Kayden later enables Azure deployment from CI,
   use an approval-gated environment, a scoped federated workload identity and
   separate deployment and runtime grants. Keep schema rollout and restore operator
   gated.

## Decisions for Kayden

1. **Cost and availability.** Approve F1 plus hard-pause free SQL for an intermittent
   trial, or allocate about \$18.04/month plus extras for B1 plus Basic and a paid restore.
   Confirm subscription type, region and spending cap. Decide whether to demo locally
   if the quota, cold start or measured SQL throughput is unsuitable.
2. **Identity and network exposure.** Approve separate contained SQL users with
   Key Vault references and restricted public endpoints for the trial, or fund and
   validate private networking and distinct managed identities before deployment.
   Confirm who can grant the roles and whose IPs can reach the app.
3. **Recovery and retention scope.** Confirm whether the one-hour/four-hour targets
   cover region loss, whether six-year audit retention requires LTR or an independent
   evidence copy, and whether Enke expects externally stored ledger digests,
   customer-managed keys or end-to-end app-worker TLS. Decide who owns restore
   drills, key recovery, cost review and deletion.

Remaining implementation risks include the actual 3.13 image driver package, Key Vault
reference propagation, egress IP changes, SQL resume and Basic throughput, browser
proxy/header behavior and retention when deleting the group. The Azure control plane,
worker and SQL endpoint were not contacted in this planning session. There are no
Azure compatibility, cost, drill or acceptance results for this repo yet.

## Script and module notes for Prof. Enke

| Script or module | What it does and why | Question Prof. Enke might ask |
| --- | --- | --- |
| Azure provisioning and firewall commands | Create scoped resources, verify the subscription and restrict SQL and app ingress. | How is an App Service outbound IP rule different from a private endpoint? |
| `00_server_local.sql` | Enables contained authentication on the local instance. Azure SQL already supports contained users. | Why does the Azure bootstrap skip `sp_configure`? |
| `01_database.sql` | Creates the local partially contained database. Azure provisioning selects SKU and backups before the schema build. | Which of the Azure settings are selected when the database is created? |
| `02_schemas.sql` | Establishes dbo-owned schemas and enables ownership chaining for procedures. | How does a caller run a procedure without table access? |
| `03_principals.sql` | Creates the deploy and serving users and attaches their roles, preserving the per-role boundary without instance logins. | Which user can migrate Django tables and why is it absent on the web worker? |
| `10_ref_tables.sql`, `11_clinical_tables.sql`, `12_audit_tables.sql`, `13_app_tables.sql` | Build lookups, clinical history, append-only audit and temporal settings. Azure provides the relevant engine features. | How does the temporal history answer a different question from the ledger? |
| `20_views.sql`, `30`–`36`, `40_rpt_reports.sql` | Implement the same data contract and keep role and audit behavior in SQL. | What commits before an audited query returns data? |
| `50_grants.sql`, `51_grants_intake_flags.sql`, `52_grants_amend_worklist.sql` | Grant execution at object scope and keep role checks independent of the web role mapper. | What happens if Django chooses the wrong runtime alias? |
| `60_seed_reference.sql`, `61_seed_synthetic.sql`, `seed_staff` | Populate deterministic examples without uploading a local backup. Staff start with unusable passwords. | How do you prove that an account came from the synthetic seed and still requires setup? |
| `config.settings.azure` and Gunicorn command | Set the verified host/HTTPS boundary and serve collected assets as an unprivileged app configuration. | Why does Django need to know the original request scheme behind the proxy? |
| `scripts/deploy_azure.sh` and the local setup helpers | Keep Azure schema and artifact orchestration separate from Podman and trusted local certificates. | What can rerun safely, and which principal change would rotate passwords? |
| Azure PITR commands and `scripts/restore_drill.sh` | Use Azure-managed backups on the deployed target and a native backup chain locally. Both workflows validate a separate recovery database. | Which observations prove the RPO and RTO in the selected region? |
