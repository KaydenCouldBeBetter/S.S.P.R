-- LOCAL SERVER ONLY. Run as sa against master with the sqlcmd variable DB_NAME.
-- On Azure the database is created with the Azure CLI, so this script is skipped there.
SET NOCOUNT ON;

IF DB_ID(N'$(DB_NAME)') IS NULL
    CREATE DATABASE [$(DB_NAME)] CONTAINMENT = PARTIAL;
GO
