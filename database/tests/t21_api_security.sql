-- Tests of the shared security pattern. Run as sa, against db_lab2_test only. Safe to run again.
SET NOCOUNT ON;
IF DB_NAME() <> N'db_lab2_test' THROW 50100, 'Tests run only in db_lab2_test.', 1;
GO
CREATE TABLE #t (Nurse int, Ma int, Desk int, Manager int, Disabled int, Mark bigint);
INSERT #t
SELECT (SELECT id FROM web.StaffUser WHERE username = N'jbeck'),
       (SELECT id FROM web.StaffUser WHERE username = N'tsalas'),
       (SELECT id FROM web.StaffUser WHERE username = N'rfontaine'),
       (SELECT id FROM web.StaffUser WHERE username = N'lmercer'),
       (SELECT id FROM web.StaffUser WHERE username = N'cdoyle'),
       ISNULL((SELECT MAX(AuditEventId) FROM audit.AuditEvent), 0);
GO
-- Runs @sql as a database user and expects an error number (0 = success).
CREATE OR ALTER PROCEDURE #as
    @label nvarchar(200), @user sysname, @sql nvarchar(max), @error int
AS
BEGIN
    DECLARE @got int = 0, @message nvarchar(2048) = N'';
    DECLARE @batch nvarchar(max) = N'EXECUTE AS USER = ' + QUOTENAME(@user, '''') + N'; ' + @sql;
    BEGIN TRY
        EXEC sys.sp_executesql @batch;   -- the impersonation ends when this batch ends
    END TRY
    BEGIN CATCH
        SELECT @got = ERROR_NUMBER(), @message = ERROR_MESSAGE();
    END CATCH;
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    IF @got = @error PRINT CONCAT(N'PASS t21 ', @label);
    ELSE PRINT CONCAT(N'FAIL t21 ', @label, N' (expected ', @error, N', got ', @got, N' ', @message, N')');
END;
GO
-- The actor check ---------------------------------------------------------------------------------
EXEC #as N'a free-text duplicate override reason is refused before it reaches the audit ledger', N'rt_frontdesk',
    N'DECLARE @a int = (SELECT Desk FROM #t), @id int; EXEC api.usp_Patient_Register @ActingUserId = @a,
      @FirstName = N''Sweep'', @LastName = N''Override'', @DateOfBirth = ''1990-01-02'', @SexAtBirth = ''U'',
      @AddressLine1 = N''1 Example Road'', @City = N''Testville'', @StateCode = ''NY'', @PostalCode = ''00000'',
      @Phone = ''0000000000'', @OverrideReason = N''Free text that could hold patient details'', @NewPatientId = @id OUTPUT;', 50006;
EXEC #as N'a listed override reason in other letter case is refused too', N'rt_frontdesk',
    N'DECLARE @a int = (SELECT Desk FROM #t), @id int; EXEC api.usp_Patient_Register @ActingUserId = @a,
      @FirstName = N''Sweep'', @LastName = N''Override'', @DateOfBirth = ''1990-01-02'', @SexAtBirth = ''U'',
      @AddressLine1 = N''1 Example Road'', @City = N''Testville'', @StateCode = ''NY'', @PostalCode = ''00000'',
      @Phone = ''0000000000'', @OverrideReason = N''shared household PHONE'', @NewPatientId = @id OUTPUT;', 50006;
EXEC #as N'a nurse''s ID sent down the Front Desk connection is denied', N'rt_frontdesk',
    N'DECLARE @a int = (SELECT Nurse FROM #t); EXEC api.usp_Patient_Search @ActingUserId = @a, @LastNamePrefix = N''zz'';', 50001;
EXEC #as N'a disabled account is denied', N'rt_ma',
    N'DECLARE @a int = (SELECT Disabled FROM #t); EXEC api.usp_Patient_Search @ActingUserId = @a, @LastNamePrefix = N''zz'';', 50001;
EXEC #as N'an unknown user is denied', N'rt_ma',
    N'EXEC api.usp_Patient_Search @ActingUserId = -1, @LastNamePrefix = N''zz'';', 50001;
EXEC #as N'a missing user ID is denied', N'rt_ma',
    N'EXEC api.usp_Patient_Search @ActingUserId = NULL, @LastNamePrefix = N''zz'';', 50001;
GO
IF (SELECT COUNT(*) FROM audit.AuditEvent
    WHERE AuditEventId > (SELECT Mark FROM #t) AND EventType = 'AccessDenied' AND Outcome = 'Denied'
      AND ObjectType = 'Patient_Search') = 4
    PRINT 'PASS t21 all four denials left audit rows';
ELSE PRINT 'FAIL t21 denial rows';
IF EXISTS (SELECT 1 FROM audit.AuditEvent
           WHERE AuditEventId > (SELECT Mark FROM #t) AND Username = N'cdoyle' AND RoleCode = 'MedicalAssistant')
    PRINT 'PASS t21 a denial records the name and role at the time';
ELSE PRINT 'FAIL t21 name and role snapshot';
GO
-- A caller cannot arrange to roll audit rows back -------------------------------------------------
EXEC #as N'a call inside a caller''s transaction is refused', N'rt_frontdesk',
    N'DECLARE @a int = (SELECT Desk FROM #t); BEGIN TRANSACTION; EXEC api.usp_Payer_List @ActingUserId = @a;', 50002;
EXEC #as N'INSERT ... EXEC is refused as a transaction', N'rt_frontdesk',
    N'DECLARE @a int = (SELECT Desk FROM #t); CREATE TABLE #x (PayerId int, PayerName nvarchar(100), PayerType varchar(12)); INSERT #x EXEC api.usp_Payer_List @ActingUserId = @a;', 50002;
GO
EXEC #as N'identity correction refuses a caller transaction', N'rt_frontdesk',
    N'DECLARE @a int = (SELECT Desk FROM #t); BEGIN TRANSACTION;
      EXEC api.usp_Patient_CorrectIdentity @ActingUserId = @a, @PatientId = -1, @RowVer = 0x00, @ChangeReason = N''PhotoId'';', 50002;
EXEC #as N'check-in cancellation refuses a caller transaction', N'rt_frontdesk',
    N'DECLARE @a int = (SELECT Desk FROM #t); BEGIN TRANSACTION;
      EXEC api.usp_Encounter_CancelCheckIn @ActingUserId = @a, @PatientId = -1, @EncounterId = -1, @ChangeReason = N''PatientLeft'';', 50002;
GO
EXEC #as N'practice settings read refuses a caller transaction', N'rt_manager',
    N'DECLARE @a int = (SELECT Manager FROM #t);
      BEGIN TRANSACTION; EXEC api.usp_PracticeSetting_Get @ActingUserId = @a;', 50002;
EXEC #as N'practice settings save refuses a caller transaction', N'rt_manager',
    N'DECLARE @a int = (SELECT Manager FROM #t);
      BEGIN TRANSACTION; EXEC api.usp_PracticeSetting_Save @ActingUserId = @a, @ExpectedVersion = 0x00, @Settings = N''{}'';', 50002;
EXEC #as N'Practice Manager cannot update configuration directly', N'rt_manager',
    N'UPDATE app.PracticeSetting SET SettingValue = N''1'' WHERE SettingKey = ''FollowUpMonths'';', 229;
GO
-- The implicit-transaction case is tested through a real sign-in in app/tests/check_api.py.
-- Internal procedures and tables are out of reach ------------------------------------------------
EXEC #as N'a runtime user cannot write audit rows through the internal procedure', N'rt_nurse',
    N'EXEC app.usp_WriteAudit @ActingUserId = 1, @EventType = ''View'', @ClientIp = NULL;', 229;
EXEC #as N'a runtime user cannot read the audit table', N'rt_nurse', N'SELECT TOP (1) * FROM audit.AuditEvent;', 229;
EXEC #as N'a runtime user cannot read a clinical table', N'rt_provider', N'SELECT TOP (1) * FROM clinical.Patient;', 229;
EXEC #as N'a runtime user cannot read a helper view', N'rt_provider', N'SELECT TOP (1) * FROM clinical.vw_ActiveMedication;', 229;
GO
-- Security events from Django --------------------------------------------------------------------
EXEC #as N'web_app logs a failed sign-in', N'web_app',
    N'EXEC audit.usp_LogSecurityEvent @EventType = ''SignInFailed'', @Outcome = ''Failure'', @Username = N''nosuchuser'', @ClientIp = ''127.0.0.1'';', 0;
EXEC #as N'web_app cannot change a staff role outside the audited admin flow', N'web_app',
    N'UPDATE web.StaffUser SET RoleCode = RoleCode WHERE 1 = 0;', 230;
EXEC #as N'web_app cannot forge a chart view', N'web_app',
    N'EXEC audit.usp_LogSecurityEvent @EventType = ''View'', @Outcome = ''Success'';', 50006;
EXEC #as N'web_app cannot attach a patient to a sign-in event', N'web_app',
    N'EXEC audit.usp_LogSecurityEvent @EventType = ''SignIn'', @Outcome = ''Success'', @PatientId = 1;', 50006;
EXEC #as N'a runtime user cannot log security events', N'rt_nurse',
    N'EXEC audit.usp_LogSecurityEvent @EventType = ''SignIn'', @Outcome = ''Success'';', 229;
GO
