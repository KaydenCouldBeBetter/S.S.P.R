-- LOCAL SERVER ONLY. Run as sa against master, through scripts/enable_tde.sh.
-- NFR-08: the certificate that protects each encrypted database's encryption key. It sits in master,
-- protected by master's database master key, apart from the backup certificate so either can be
-- replaced alone. Azure SQL Database encrypts every database with a service-managed key, so this
-- script is skipped there.
SET NOCOUNT ON;

IF NOT EXISTS (SELECT 1 FROM sys.symmetric_keys WHERE name = N'##MS_DatabaseMasterKey##')
    THROW 50001, N'master has no database master key. Run scripts/enable_tde.sh, which creates it.', 1;

IF NOT EXISTS (SELECT 1 FROM sys.certificates WHERE name = N'db_lab2_tde_cert')
    CREATE CERTIFICATE db_lab2_tde_cert
        WITH SUBJECT = N'DB Lab 2 transparent data encryption', EXPIRY_DATE = N'2031-12-31';
GO
