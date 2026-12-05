-- LOCAL SERVER ONLY. Run as sa against master.
-- Allows contained database users, whose passwords live in the database instead of the server.
-- Azure SQL Database supports contained users natively, so this script is skipped there.
SET NOCOUNT ON;

IF (SELECT CONVERT(int, value_in_use) FROM sys.configurations
    WHERE name = N'contained database authentication') <> 1
BEGIN
    EXEC sp_configure 'contained database authentication', 1;
    RECONFIGURE;
END;
GO
