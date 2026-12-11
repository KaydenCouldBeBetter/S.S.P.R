-- Run as deploy. Spec 08 §9.4 (Kayden's decision): respiratory rate, pain, position and a short note on each
-- set of vitals. Nullable columns added in place, so existing databases keep their rows; on a versioned table
-- SQL Server adds the same columns to history.Vitals. Safe to run again: each step checks first.
-- Ranges confirmed by Kayden (Dec 11, 2026): respiratory rate 4-60 per minute, pain 0-10, note up to 200 characters.
SET NOCOUNT ON;
GO
IF COL_LENGTH(N'clinical.Vitals', N'RespRatePerMin') IS NULL
    ALTER TABLE clinical.Vitals ADD RespRatePerMin tinyint NULL
        CONSTRAINT CK_Vitals_RespRate CHECK (RespRatePerMin BETWEEN 4 AND 60);
GO
IF COL_LENGTH(N'clinical.Vitals', N'PainScore') IS NULL
    ALTER TABLE clinical.Vitals ADD PainScore tinyint NULL
        CONSTRAINT CK_Vitals_Pain CHECK (PainScore BETWEEN 0 AND 10);
GO
IF COL_LENGTH(N'clinical.Vitals', N'Position') IS NULL
    ALTER TABLE clinical.Vitals ADD Position varchar(8) NULL
        CONSTRAINT CK_Vitals_Position CHECK (Position IN ('Sitting', 'Standing', 'Lying'));
GO
IF COL_LENGTH(N'clinical.Vitals', N'VitalsNote') IS NULL
    ALTER TABLE clinical.Vitals ADD VitalsNote nvarchar(200) NULL
        CONSTRAINT CK_Vitals_Note CHECK (LEN(VitalsNote) > 0);
GO
-- Respiratory rate and pain are measurements too, so a set with only one of them is a valid entry.
-- Position and the note describe a measurement and are never enough on their own.
-- The drop and the add are one transaction, so a failure never leaves the table without the rule.
SET XACT_ABORT ON;
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints
               WHERE parent_object_id = OBJECT_ID(N'clinical.Vitals') AND name = N'CK_Vitals_AnyMeasurement'
                 AND definition LIKE N'%RespRatePerMin%')
BEGIN
    BEGIN TRANSACTION;
    IF EXISTS (SELECT 1 FROM sys.check_constraints
               WHERE parent_object_id = OBJECT_ID(N'clinical.Vitals') AND name = N'CK_Vitals_AnyMeasurement')
        ALTER TABLE clinical.Vitals DROP CONSTRAINT CK_Vitals_AnyMeasurement;
    ALTER TABLE clinical.Vitals ADD CONSTRAINT CK_Vitals_AnyMeasurement CHECK (
           SystolicMmHg IS NOT NULL OR PulseBpm IS NOT NULL OR TempF IS NOT NULL
        OR WeightLb IS NOT NULL OR HeightIn IS NOT NULL OR SpO2Pct IS NOT NULL
        OR RespRatePerMin IS NOT NULL OR PainScore IS NOT NULL);
    COMMIT TRANSACTION;
END;
GO
