-- Run as the server admin inside the application database.
-- Passwords arrive as sqlcmd variables read from environment variables; none are written here.
-- Running again resets each password to the current value, so the database and .env stay in step.
SET NOCOUNT ON;
GO
-- One database role per clinical role. Procedure grants go to these roles (50_grants.sql).
IF DATABASE_PRINCIPAL_ID(N'role_provider') IS NULL  CREATE ROLE role_provider;
IF DATABASE_PRINCIPAL_ID(N'role_nurse') IS NULL     CREATE ROLE role_nurse;
IF DATABASE_PRINCIPAL_ID(N'role_ma') IS NULL        CREATE ROLE role_ma;
IF DATABASE_PRINCIPAL_ID(N'role_frontdesk') IS NULL CREATE ROLE role_frontdesk;
IF DATABASE_PRINCIPAL_ID(N'role_billing') IS NULL   CREATE ROLE role_billing;
IF DATABASE_PRINCIPAL_ID(N'role_manager') IS NULL   CREATE ROLE role_manager;
IF DATABASE_PRINCIPAL_ID(N'role_sysadmin') IS NULL  CREATE ROLE role_sysadmin;
GO
-- deploy: setup scripts and Django migrations. Its default schema is why Django's tables land in web.
IF DATABASE_PRINCIPAL_ID(N'deploy') IS NULL
    CREATE USER deploy WITH PASSWORD = '$(DB_DEPLOY_PASSWORD)', DEFAULT_SCHEMA = web;
ELSE
    ALTER USER deploy WITH PASSWORD = '$(DB_DEPLOY_PASSWORD)', DEFAULT_SCHEMA = web;
GO
-- web_app: Django's sign-in machinery only.
IF DATABASE_PRINCIPAL_ID(N'web_app') IS NULL
    CREATE USER web_app WITH PASSWORD = '$(DB_WEB_APP_PASSWORD)', DEFAULT_SCHEMA = web;
ELSE
    ALTER USER web_app WITH PASSWORD = '$(DB_WEB_APP_PASSWORD)', DEFAULT_SCHEMA = web;
GO
-- One runtime user per clinical role. They receive no permission except through their role.
IF DATABASE_PRINCIPAL_ID(N'rt_provider') IS NULL
    CREATE USER rt_provider WITH PASSWORD = '$(DB_RT_PROVIDER_PASSWORD)';
ELSE
    ALTER USER rt_provider WITH PASSWORD = '$(DB_RT_PROVIDER_PASSWORD)';
IF DATABASE_PRINCIPAL_ID(N'rt_nurse') IS NULL
    CREATE USER rt_nurse WITH PASSWORD = '$(DB_RT_NURSE_PASSWORD)';
ELSE
    ALTER USER rt_nurse WITH PASSWORD = '$(DB_RT_NURSE_PASSWORD)';
IF DATABASE_PRINCIPAL_ID(N'rt_ma') IS NULL
    CREATE USER rt_ma WITH PASSWORD = '$(DB_RT_MA_PASSWORD)';
ELSE
    ALTER USER rt_ma WITH PASSWORD = '$(DB_RT_MA_PASSWORD)';
IF DATABASE_PRINCIPAL_ID(N'rt_frontdesk') IS NULL
    CREATE USER rt_frontdesk WITH PASSWORD = '$(DB_RT_FRONTDESK_PASSWORD)';
ELSE
    ALTER USER rt_frontdesk WITH PASSWORD = '$(DB_RT_FRONTDESK_PASSWORD)';
IF DATABASE_PRINCIPAL_ID(N'rt_billing') IS NULL
    CREATE USER rt_billing WITH PASSWORD = '$(DB_RT_BILLING_PASSWORD)';
ELSE
    ALTER USER rt_billing WITH PASSWORD = '$(DB_RT_BILLING_PASSWORD)';
IF DATABASE_PRINCIPAL_ID(N'rt_manager') IS NULL
    CREATE USER rt_manager WITH PASSWORD = '$(DB_RT_MANAGER_PASSWORD)';
ELSE
    ALTER USER rt_manager WITH PASSWORD = '$(DB_RT_MANAGER_PASSWORD)';
IF DATABASE_PRINCIPAL_ID(N'rt_sysadmin') IS NULL
    CREATE USER rt_sysadmin WITH PASSWORD = '$(DB_RT_SYSADMIN_PASSWORD)';
ELSE
    ALTER USER rt_sysadmin WITH PASSWORD = '$(DB_RT_SYSADMIN_PASSWORD)';
GO
-- Adding an existing member is a no-op, so these are safe to repeat.
ALTER ROLE db_owner       ADD MEMBER deploy;
ALTER ROLE role_provider  ADD MEMBER rt_provider;
ALTER ROLE role_nurse     ADD MEMBER rt_nurse;
ALTER ROLE role_ma        ADD MEMBER rt_ma;
ALTER ROLE role_frontdesk ADD MEMBER rt_frontdesk;
ALTER ROLE role_billing   ADD MEMBER rt_billing;
ALTER ROLE role_manager   ADD MEMBER rt_manager;
ALTER ROLE role_sysadmin  ADD MEMBER rt_sysadmin;
GO
-- The only table-level grant any runtime user holds: Django's own tables, which contain no patient data.
GRANT SELECT, INSERT, UPDATE, DELETE ON SCHEMA::web TO web_app;
GO
