-- LOCAL SERVER ONLY. Run as sa against the lab database, through scripts/enable_tde.sh, with the
-- sqlcmd variable DB_TDE_CERT_THUMBPRINT: the thumbprint of the exported copy in KEY_DIR.
-- NFR-08: transparent data encryption. Data and log files, and backups, are AES-256 encrypted on disk.
-- Refuses to start unless the server's db_lab2_tde_cert is the one exported: without that copy, a
-- lost container would take the only key with it.
SET NOCOUNT ON;

IF NOT EXISTS (SELECT 1 FROM master.sys.certificates
               WHERE name = N'db_lab2_tde_cert'
                 AND thumbprint = CONVERT(varbinary(20), N'$(DB_TDE_CERT_THUMBPRINT)', 1))
    THROW 50002, N'db_lab2_tde_cert is missing or is not the exported copy. Run scripts/enable_tde.sh.', 1;

-- A key made earlier by hand, or under another certificate, is not silently accepted.
IF EXISTS (SELECT 1 FROM sys.dm_database_encryption_keys
           WHERE database_id = DB_ID()
             AND (encryptor_type NOT LIKE N'CERTIFICATE%'
                  OR encryptor_thumbprint <> CONVERT(varbinary(20), N'$(DB_TDE_CERT_THUMBPRINT)', 1)
                  OR key_algorithm <> N'AES' OR key_length <> 256))
    THROW 50003, N'This database already has an encryption key that is not AES-256 under db_lab2_tde_cert. See the TDE section of docs/security-recovery-plan.md.', 1;

IF NOT EXISTS (SELECT 1 FROM sys.dm_database_encryption_keys WHERE database_id = DB_ID())
    CREATE DATABASE ENCRYPTION KEY
        WITH ALGORITHM = AES_256
        ENCRYPTION BY SERVER CERTIFICATE db_lab2_tde_cert;
GO

IF (SELECT is_encrypted FROM sys.databases WHERE database_id = DB_ID()) = 0
    ALTER DATABASE CURRENT SET ENCRYPTION ON;
GO
