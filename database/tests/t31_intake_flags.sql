-- Exercise the nvarchar storage boundary in SQL, independently of Django's validation.
-- Enke might ask why DATALENGTH is used. A supplementary character consumes two UTF-16 units.
SET NOCOUNT ON;
IF DB_NAME() <> N'db_lab2_test' THROW 50100, 'Tests run only in db_lab2_test.', 1;
GO
DECLARE @Ma int = (SELECT id FROM web.StaffUser WHERE username = N'tsalas'),
        @Provider int = (SELECT id FROM web.StaffUser WHERE username = N'mwhitcomb'),
        @Desk int = (SELECT id FROM web.StaffUser WHERE username = N'rfontaine'),
        @Mark bigint = ISNULL((SELECT MAX(AuditEventId) FROM audit.AuditEvent), 0),
        @IntakeError int, @FlagError int;
DECLARE @Fixture TABLE (EncounterId int, RowVersion datetime2(3));
INSERT clinical.Encounter (PatientId, ProviderStaffUserId, CheckedInByStaffUserId, ModifiedByStaffUserId)
OUTPUT inserted.EncounterId, inserted.ValidFrom INTO @Fixture
VALUES (1, @Provider, @Desk, @Desk);
DECLARE @EncounterId int = (SELECT EncounterId FROM @Fixture),
        @Version datetime2(3) = (SELECT RowVersion FROM @Fixture);
DECLARE @Supplementary nvarchar(max) = CONVERT(nvarchar(2), 0x3DD842DE),
        @OverwideIntake nvarchar(max), @OverwideFlag nvarchar(max);
SET @OverwideIntake = REPLICATE(@Supplementary, 1001);
SET @OverwideFlag = REPLICATE(@Supplementary, 251);

EXECUTE AS USER = N'rt_ma';
BEGIN TRY
    EXEC api.usp_Intake_Save @ActingUserId = @Ma, @EncounterId = @EncounterId, @RowVersion = @Version,
         @ChiefComplaint = N'Synthetic complaint', @IntakeNotes = @OverwideIntake;
END TRY
BEGIN CATCH
    SET @IntakeError = ERROR_NUMBER();
END CATCH;
BEGIN TRY
    EXEC api.usp_Flag_Raise @ActingUserId = @Ma, @PatientId = 1, @EncounterId = @EncounterId,
         @FlagType = 'Allergy', @Note = @OverwideFlag;
END TRY
BEGIN CATCH
    SET @FlagError = ERROR_NUMBER();
END CATCH;
REVERT;

IF @IntakeError = 50006 AND @FlagError = 50006
    PRINT 'PASS t31 intake and flags reject overwide UTF-16 without truncation';
ELSE PRINT 'FAIL t31 malformed note accepted';
IF EXISTS (SELECT 1 FROM clinical.Encounter
           WHERE EncounterId = @EncounterId AND ValidFrom = @Version AND ChiefComplaint IS NULL AND IntakeNotes IS NULL)
   AND NOT EXISTS (SELECT 1 FROM clinical.ReconciliationFlag WHERE EncounterId = @EncounterId)
   AND NOT EXISTS (SELECT 1 FROM audit.AuditEvent WHERE AuditEventId > @Mark)
    PRINT 'PASS t31 rejected notes change neither clinical data nor ledger';
ELSE PRINT 'FAIL t31 rejected notes changed data';
GO
