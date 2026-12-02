-- Run as sa against master. Builds a DISPOSABLE database; drops and recreates it every run.
-- Passwords are sqlcmd variables read from environment variables.
SET NOCOUNT ON;
EXEC sp_configure 'contained database authentication', 1;
RECONFIGURE;
GO
IF DB_ID('db_spike') IS NOT NULL
BEGIN
    ALTER DATABASE db_spike SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
    DROP DATABASE db_spike;
END
GO
CREATE DATABASE db_spike CONTAINMENT = PARTIAL;
GO
USE db_spike;
GO
CREATE SCHEMA web AUTHORIZATION dbo;
GO
CREATE SCHEMA clinical AUTHORIZATION dbo;
GO
CREATE SCHEMA history AUTHORIZATION dbo;
GO
CREATE SCHEMA audit AUTHORIZATION dbo;
GO
CREATE SCHEMA api AUTHORIZATION dbo;
GO
CREATE USER deploy       WITH PASSWORD = '$(DB_DEPLOY_PASSWORD)',       DEFAULT_SCHEMA = web;
CREATE USER web_app      WITH PASSWORD = '$(DB_WEB_APP_PASSWORD)',      DEFAULT_SCHEMA = web;
CREATE USER rt_nurse     WITH PASSWORD = '$(DB_RT_NURSE_PASSWORD)';
CREATE USER rt_frontdesk WITH PASSWORD = '$(DB_RT_FRONTDESK_PASSWORD)';
ALTER ROLE db_owner ADD MEMBER deploy;
CREATE ROLE role_nurse;
CREATE ROLE role_frontdesk;
ALTER ROLE role_nurse     ADD MEMBER rt_nurse;
ALTER ROLE role_frontdesk ADD MEMBER rt_frontdesk;
GRANT SELECT, INSERT, UPDATE, DELETE ON SCHEMA::web TO web_app;
GO
