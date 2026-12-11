# Azure deployment (as built, Dec 11, 2026)

Live site: **https://db-lab-2-demo-2b666b.azurewebsites.net**. Synthetic data only. The plan and its research
are in [azure-deployment-plan.md](azure-deployment-plan.md); this page records what was actually built.
It is designed to support HIPAA Security Rule safeguards; it is not certified.

## What runs where

| Resource | Name | Tier | Region | Cost |
|---|---|---|---|---|
| Resource group | `db-lab-2-rg` | | | |
| App Service plan (Linux) | `db-lab-2-plan` | F1 Free | East US 2 | $0 |
| Web app (Python 3.13, Gunicorn) | `db-lab-2-demo-2b666b` | | East US 2 | $0 |
| Azure SQL logical server | `db-lab-2-sql-735717` | | Central US | $0 |
| Azure SQL database | `db_lab2` | General Purpose serverless, **free offer**, pauses (doesn't bill) when the monthly free quota runs out | Central US | $0 |

The subscription is Azure for Students, which allows five regions. F1 had no quota in Central US and East US 2
wasn't accepting new SQL servers, so the app and database sit in neighbouring regions. That adds about 30 ms
per database call.

## Security settings

- HTTPS only; HTTP redirects to HTTPS. TLS 1.2 minimum on the app and the SQL server. FTP deployment is off.
- The SQL firewall admits only the web app's outbound addresses (25 rules, `app-outbound-*`). Schema work
  from a workstation needs a temporary rule for that address, removed afterwards.
- Every connection verifies the SQL server's certificate (`TrustServerCertificate=no`), unlike the local
  container. Azure SQL encrypts data at rest (TDE) by default; checked: `Enabled`.
- The same least-privilege users as locally: `web_app` for sign-in, one `rt_*` user per role with `EXECUTE`
  only, checked on Azure: each is in its own role and can't read clinical tables. The audit tables are
  append-only ledger tables and the clinical tables keep temporal history, also checked on Azure.
- Secrets live only in App Service application settings and in `.env.azure` on Kayden's computer (mode 600,
  not in Git). The app gets no `deploy` or server-admin password. New passwords, none shared with local.
- Same Django settings as local serving plus `config.settings.azure`: allowed host and CSRF origin from the
  environment, the proxy's `X-Forwarded-Proto` trusted for HTTPS, secure cookies, HSTS, static files from
  WhiteNoise. The access log records method, path and status, never query strings.

## Demo accounts

One synthetic account per role has a password; the list is in `~/db-lab-2-keys/azure-demo-accounts.txt`
(not in Git). Each account asks for an authenticator app (TOTP) at first sign-in, so whoever signs in first
holds that account's codes. Passwords were set with the same bootstrap as the local quick start, so they
aren't audited; later resets go through Staff accounts and are.

## Limits of the free tier

- **Cold starts.** F1 sleeps when idle, and the database pauses after an hour without connections. The first
  request after a pause can take up to a minute.
- **Quotas.** F1 allows 60 CPU minutes a day. The database's free amount is 100,000 vCore-seconds a month;
  when it runs out, the database pauses until the next month instead of billing.
- **Backups.** Azure keeps 7 days of point-in-time restore with locally redundant storage. A restore target
  would be a paid database, so no restore was run on Azure.
- **Client address.** Behind App Service's front end, the address in audit rows is the proxy's, not the
  workstation's.
- **Not tested on Azure:** the full SQL and web test suites (they write permanent rows and need the `sa`
  role), and the screens past MFA enrollment. Kayden checks those by hand.

## Redeploying

```bash
cd db-lab-2
# app code: collect static files with the Azure settings, zip app/ (no tests or caches), then
az webapp deploy -g db-lab-2-rg -n db-lab-2-demo-2b666b --src-path app.zip --type zip
# database changes: add a temporary firewall rule for this computer, then
AZ_SQL_SERVER=db-lab-2-sql-735717 AZ_SQL_ADMIN=dblab2admin DB_NAME=db_lab2 ./scripts/azure_db.sh
# and delete the temporary rule
```

To remove everything: `az group delete -n db-lab-2-rg`. This deletes the database and its backups.

**Enke might ask:** why App Service settings instead of Key Vault? Key Vault is metered, and the goal was
zero cost. App Service encrypts its settings at rest and shows them only to people with access to the app.
Key Vault references would be the next step for a real practice.
