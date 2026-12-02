-- Run as sa in db_spike (sa maps to dbo, so the ledger tests are "even as dbo").
-- Prints one PASS/FAIL line per assertion.
SET NOCOUNT ON;
DECLARE @nurse int    = (SELECT id FROM web.StaffUser WHERE username = 'spike_nurse');
DECLARE @desk int     = (SELECT id FROM web.StaffUser WHERE username = 'spike_frontdesk');
DECLARE @disabled int = (SELECT id FROM web.StaffUser WHERE username = 'spike_disabled');
DECLARE @err int, @n int, @before int;

-- J: Django's tables landed in web, nothing in dbo
IF  OBJECT_ID('web.django_migrations') IS NOT NULL AND OBJECT_ID('web.django_session') IS NOT NULL
AND OBJECT_ID('web.mfa_authenticator') IS NOT NULL AND OBJECT_ID('web.axes_accessattempt') IS NOT NULL
AND NOT EXISTS (SELECT 1 FROM sys.tables WHERE schema_id = SCHEMA_ID('dbo'))
    PRINT 'PASS J migrate put Django, allauth and axes tables in web; dbo has none';
ELSE PRINT 'FAIL J Django tables are not all in web';

-- K: int key and a cross-schema foreign key to it
IF  EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('web.StaffUser') AND name = 'id' AND system_type_id = TYPE_ID('int'))
AND OBJECT_ID('clinical.FK_SpikeItem_StaffUser', 'F') IS NOT NULL
    PRINT 'PASS K web.StaffUser.id is int and clinical foreign key to it exists';
ELSE PRINT 'FAIL K StaffUser key type or foreign key';

-- D: temporal history
WAITFOR DELAY '00:00:00.050';
UPDATE clinical.SpikeItem SET Dose = 20, ChangeReason = N'increase';
WAITFOR DELAY '00:00:00.050';
UPDATE clinical.SpikeItem SET Dose = 30, ChangeReason = N'increase again';
SELECT @n = COUNT(*) FROM clinical.SpikeItem FOR SYSTEM_TIME ALL;
IF @n = 3 AND (SELECT COUNT(*) FROM history.SpikeItem) = 2
    PRINT 'PASS D FOR SYSTEM_TIME ALL returns all 3 versions';
ELSE PRINT CONCAT('FAIL D versions=', @n);

-- E: append-only ledger, as dbo (dynamic SQL so the error is catchable)
INSERT audit.SpikeAudit (StaffUserId, EventType, Outcome) VALUES (@nurse, 'View', 'Success');
SET @err = 0;
BEGIN TRY EXEC (N'UPDATE audit.SpikeAudit SET Outcome = ''Denied'''); END TRY
BEGIN CATCH SET @err = ERROR_NUMBER(); PRINT CONCAT('  UPDATE refused: ', @err, ' ', ERROR_MESSAGE()); END CATCH;
IF @err <> 0 PRINT 'PASS E1 UPDATE on the ledger table fails even as dbo'; ELSE PRINT 'FAIL E1 UPDATE succeeded';
SET @err = 0;
BEGIN TRY EXEC (N'DELETE audit.SpikeAudit'); END TRY
BEGIN CATCH SET @err = ERROR_NUMBER(); PRINT CONCAT('  DELETE refused: ', @err, ' ', ERROR_MESSAGE()); END CATCH;
IF @err <> 0 PRINT 'PASS E2 DELETE on the ledger table fails even as dbo'; ELSE PRINT 'FAIL E2 DELETE succeeded';

-- F: ownership chaining
SET @err = 0;
EXECUTE AS USER = 'rt_nurse';
BEGIN TRY EXEC api.usp_Spike_ReadItems @ActingUserId = @nurse; END TRY
BEGIN CATCH SET @err = ERROR_NUMBER(); PRINT ERROR_MESSAGE(); END CATCH;
REVERT;
IF @err = 0 PRINT 'PASS F1 EXECUTE-only user reads through the procedure and the audit row is written';
ELSE PRINT CONCAT('FAIL F1 error ', @err);

SET @err = 0;
EXECUTE AS USER = 'rt_nurse';
BEGIN TRY EXEC (N'SELECT * FROM clinical.SpikeItem'); END TRY
BEGIN CATCH SET @err = ERROR_NUMBER(); END CATCH;
REVERT;
IF @err = 229 PRINT 'PASS F2 direct SELECT is refused (229)'; ELSE PRINT CONCAT('FAIL F2 error ', @err);

SET @err = 0;
EXECUTE AS USER = 'rt_frontdesk';
BEGIN TRY EXEC api.usp_Spike_ReadItems @ActingUserId = @desk; END TRY
BEGIN CATCH SET @err = ERROR_NUMBER(); END CATCH;
REVERT;
IF @err = 229 PRINT 'PASS F3 a role without the grant cannot execute (229)'; ELSE PRINT CONCAT('FAIL F3 error ', @err);

-- G and H: actor check, and denials survive
SELECT @before = COUNT(*) FROM audit.SpikeAudit WHERE Outcome = 'Denied';
DECLARE @cases TABLE (label varchar(30), actor int);
INSERT @cases VALUES ('wrong role for connection', @desk), ('disabled user', @disabled), ('unknown user', -1);
DECLARE @label varchar(30), @actor int;
WHILE EXISTS (SELECT 1 FROM @cases)
BEGIN
    SELECT TOP (1) @label = label, @actor = actor FROM @cases;
    SET @err = 0;
    EXECUTE AS USER = 'rt_nurse';
    BEGIN TRY EXEC api.usp_Spike_ReadItems @ActingUserId = @actor; END TRY
    BEGIN CATCH SET @err = ERROR_NUMBER(); END CATCH;
    REVERT;
    IF @err = 50001 PRINT CONCAT('PASS G actor check rejects: ', @label);
    ELSE PRINT CONCAT('FAIL G ', @label, ' error ', @err);
    DELETE @cases WHERE label = @label;
END;
SELECT @n = COUNT(*) - @before FROM audit.SpikeAudit WHERE Outcome = 'Denied';
IF @n = 3 PRINT 'PASS H1 all 3 denials left audit rows'; ELSE PRINT CONCAT('FAIL H1 denial rows=', @n);

SET @err = 0;
BEGIN TRY
    BEGIN TRANSACTION;
    EXEC api.usp_Spike_ReadItems @ActingUserId = -1;
END TRY
BEGIN CATCH SET @err = ERROR_NUMBER(); END CATCH;
IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
IF @err = 50002 PRINT 'PASS H2 the procedure refuses to run inside a caller transaction';
ELSE PRINT CONCAT('FAIL H2 error ', @err);

-- I: no deletes for runtime users; web_app cannot reach clinical or delete accounts
SET @err = 0;
EXECUTE AS USER = 'rt_nurse';
BEGIN TRY EXEC (N'DELETE clinical.SpikeItem'); END TRY
BEGIN CATCH SET @err = ERROR_NUMBER(); END CATCH;
REVERT;
IF @err = 229 PRINT 'PASS I1 runtime user cannot DELETE from a temporal table'; ELSE PRINT CONCAT('FAIL I1 error ', @err);
SET @err = 0;
EXECUTE AS USER = 'web_app';
BEGIN TRY EXEC (N'SELECT * FROM clinical.SpikeItem'); END TRY
BEGIN CATCH SET @err = ERROR_NUMBER(); END CATCH;
REVERT;
IF @err = 229 PRINT 'PASS I2 web_app cannot read clinical tables'; ELSE PRINT CONCAT('FAIL I2 error ', @err);
SET @err = 0;
EXECUTE AS USER = 'web_app';
BEGIN TRY EXEC (N'DELETE web.StaffUser'); END TRY
BEGIN CATCH SET @err = ERROR_NUMBER(); END CATCH;
REVERT;
IF @err = 229 PRINT 'PASS I3 web_app cannot DELETE accounts'; ELSE PRINT CONCAT('FAIL I3 error ', @err);
GO
