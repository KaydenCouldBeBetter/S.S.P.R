-- Run as the server admin inside the application database.
-- Every schema is owned by dbo, so a procedure can read its tables through ownership chaining
-- while the caller holds no table permission at all.
SET NOCOUNT ON;
GO
IF SCHEMA_ID(N'web') IS NULL      EXEC (N'CREATE SCHEMA web AUTHORIZATION dbo');      -- Django tables
GO
IF SCHEMA_ID(N'clinical') IS NULL EXEC (N'CREATE SCHEMA clinical AUTHORIZATION dbo'); -- patient data
GO
IF SCHEMA_ID(N'history') IS NULL  EXEC (N'CREATE SCHEMA history AUTHORIZATION dbo');  -- past row versions
GO
IF SCHEMA_ID(N'audit') IS NULL    EXEC (N'CREATE SCHEMA audit AUTHORIZATION dbo');    -- append-only logs
GO
IF SCHEMA_ID(N'ref') IS NULL      EXEC (N'CREATE SCHEMA ref AUTHORIZATION dbo');      -- code lists
GO
IF SCHEMA_ID(N'app') IS NULL      EXEC (N'CREATE SCHEMA app AUTHORIZATION dbo');      -- settings, internals
GO
IF SCHEMA_ID(N'api') IS NULL      EXEC (N'CREATE SCHEMA api AUTHORIZATION dbo');      -- procedures the app calls
GO
IF SCHEMA_ID(N'rpt') IS NULL      EXEC (N'CREATE SCHEMA rpt AUTHORIZATION dbo');      -- report procedures
GO
