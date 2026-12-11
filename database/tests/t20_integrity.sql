-- Integrity tests. Run as sa, against db_lab2_test only: the rows written here are permanent.
-- Prints one PASS or FAIL line per assertion. Safe to run again.
SET NOCOUNT ON;
IF DB_NAME() <> N'db_lab2_test' THROW 50100, 'Tests run only in db_lab2_test.', 1;
GO
CREATE OR ALTER PROCEDURE #expect_error
    @label  nvarchar(200),
    @sql    nvarchar(max),
    @error  int,
    @needle nvarchar(100) = NULL     -- usually the constraint name, to prove which rule fired
AS
BEGIN
    DECLARE @got int = 0, @message nvarchar(2048) = N'';
    BEGIN TRY
        EXEC sys.sp_executesql @sql;
    END TRY
    BEGIN CATCH
        SELECT @got = ERROR_NUMBER(), @message = ERROR_MESSAGE();
    END CATCH;
    IF @got = @error AND (@needle IS NULL OR CHARINDEX(@needle, @message) > 0)
        PRINT CONCAT(N'PASS t20 ', @label);
    ELSE
        PRINT CONCAT(N'FAIL t20 ', @label, N' (expected ', @error, N', got ', @got, N' ', @message, N')');
END;
GO
-- Catalog: the shape the design promises --------------------------------------------------------
DECLARE @n int;
SELECT @n = COUNT(*) FROM sys.tables WHERE schema_id = SCHEMA_ID(N'clinical');
IF @n = 13 PRINT 'PASS t20 clinical has 13 tables'; ELSE PRINT CONCAT('FAIL t20 clinical tables=', @n);
SELECT @n = COUNT(*) FROM sys.tables WHERE temporal_type = 2;
IF @n = 11 PRINT 'PASS t20 11 tables are system-versioned'; ELSE PRINT CONCAT('FAIL t20 temporal tables=', @n);
SELECT @n = COUNT(*) FROM sys.tables AS t JOIN sys.tables AS h ON h.object_id = t.history_table_id
WHERE t.temporal_type = 2 AND h.schema_id = SCHEMA_ID(N'history');
IF @n = 11 PRINT 'PASS t20 every history table is in the history schema'; ELSE PRINT CONCAT('FAIL t20 history=', @n);
SELECT @n = COUNT(*) FROM sys.tables WHERE schema_id = SCHEMA_ID(N'audit') AND ledger_type_desc = N'APPEND_ONLY_LEDGER_TABLE';
IF @n = 2 PRINT 'PASS t20 both audit tables are append-only ledger tables'; ELSE PRINT CONCAT('FAIL t20 ledger=', @n);
SELECT @n = COUNT(*) FROM sys.columns AS c JOIN sys.tables AS t ON t.object_id = c.object_id
WHERE t.schema_id = SCHEMA_ID(N'clinical') AND c.name = N'RowVer';
IF @n = 5 PRINT 'PASS t20 five tables carry RowVer'; ELSE PRINT CONCAT('FAIL t20 RowVer columns=', @n);
SELECT @n = COUNT(*) FROM sys.tables WHERE schema_id = SCHEMA_ID(N'dbo');
IF @n = 0 PRINT 'PASS t20 nothing was created in dbo'; ELSE PRINT CONCAT('FAIL t20 dbo tables=', @n);
SELECT @n = COUNT(*) FROM sys.objects
WHERE schema_id IN (SCHEMA_ID(N'clinical'), SCHEMA_ID(N'audit'), SCHEMA_ID(N'ref'), SCHEMA_ID(N'app'), SCHEMA_ID(N'history'))
  AND principal_id IS NOT NULL;
IF @n = 0 PRINT 'PASS t20 every object inherits dbo ownership (needed for ownership chaining)';
ELSE PRINT CONCAT('FAIL t20 objects with their own owner=', @n);
GO
-- Fixtures: one synthetic patient and encounter per run ------------------------------------------
DECLARE @staff int = (SELECT id FROM web.StaffUser WHERE username = N'rfontaine');
DECLARE @provider int = (SELECT id FROM web.StaffUser WHERE username = N'mwhitcomb');
IF NOT EXISTS (SELECT 1 FROM ref.DiagnosisCode WHERE Code = 'I10')
    INSERT ref.DiagnosisCode (Code, Description) VALUES ('I10', N'Essential (primary) hypertension');
IF NOT EXISTS (SELECT 1 FROM ref.DiagnosisCode WHERE Code = 'E11.9')
    INSERT ref.DiagnosisCode (Code, Description) VALUES ('E11.9', N'Type 2 diabetes mellitus without complications');

CREATE TABLE #ids (PatientId int, EncounterId int, StaffId int);
INSERT clinical.Patient (FirstName, LastName, DateOfBirth, SexAtBirth, AddressLine1, City, StateCode, PostalCode, Phone, ModifiedByStaffUserId)
VALUES (N'Test', N'Integrity', '19800101', 'U', N'1 Example Road', N'Testville', 'NY', '00000', '6075550100', @staff);
DECLARE @patient int = SCOPE_IDENTITY();
INSERT clinical.Encounter (PatientId, ProviderStaffUserId, CheckedInByStaffUserId, ModifiedByStaffUserId)
VALUES (@patient, @provider, @staff, @staff);
INSERT #ids VALUES (@patient, SCOPE_IDENTITY(), @staff);

IF (SELECT MRN FROM clinical.Patient WHERE PatientId = @patient) LIKE 'HP[0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
    PRINT 'PASS t20 a medical record number is assigned automatically';
ELSE PRINT 'FAIL t20 MRN format';
GO
-- Patient ----------------------------------------------------------------------------------------
EXEC #expect_error N'an unknown staff role is rejected',
    N'UPDATE web.StaffUser SET RoleCode = ''Intruder'' WHERE id = (SELECT MIN(id) FROM web.StaffUser)', 547, N'CK_StaffUser_RoleCode';
EXEC #expect_error N'a birth date in the future is rejected',
    N'UPDATE clinical.Patient SET DateOfBirth = DATEADD(day, 2, GETUTCDATE()) WHERE PatientId = (SELECT PatientId FROM #ids)', 547, N'CK_Patient_DateOfBirth';
EXEC #expect_error N'a lower-case state code is rejected',
    N'UPDATE clinical.Patient SET StateCode = ''ny'' WHERE PatientId = (SELECT PatientId FROM #ids)', 547, N'CK_Patient_StateCode';
EXEC #expect_error N'a punctuated phone number is rejected',
    N'UPDATE clinical.Patient SET Phone = ''607-555-01'' WHERE PatientId = (SELECT PatientId FROM #ids)', 547, N'CK_Patient_Phone';
EXEC #expect_error N'a malformed postal code is rejected',
    N'UPDATE clinical.Patient SET PostalCode = ''1234'' WHERE PatientId = (SELECT PatientId FROM #ids)', 547, N'CK_Patient_PostalCode';
-- Encounter --------------------------------------------------------------------------------------
EXEC #expect_error N'Signed status without a signature is rejected',
    N'UPDATE clinical.Encounter SET Status = ''Signed'' WHERE EncounterId = (SELECT EncounterId FROM #ids)', 547, N'CK_Encounter_Signature';
EXEC #expect_error N'a signature on an unsigned encounter is rejected',
    N'UPDATE clinical.Encounter SET SignedAt = SYSUTCDATETIME() WHERE EncounterId = (SELECT EncounterId FROM #ids)', 547, N'CK_Encounter_Signature';
-- Vitals -----------------------------------------------------------------------------------------
EXEC #expect_error N'an impossible blood pressure is rejected',
    N'INSERT clinical.Vitals (EncounterId, SystolicMmHg, DiastolicMmHg, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, 400, 90, StaffId, StaffId FROM #ids', 547, N'CK_Vitals_Systolic';
EXEC #expect_error N'systolic below diastolic is rejected',
    N'INSERT clinical.Vitals (EncounterId, SystolicMmHg, DiastolicMmHg, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, 80, 120, StaffId, StaffId FROM #ids', 547, N'CK_Vitals_BloodPressure';
EXEC #expect_error N'half a blood pressure is rejected',
    N'INSERT clinical.Vitals (EncounterId, SystolicMmHg, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, 120, StaffId, StaffId FROM #ids', 547, N'CK_Vitals_BloodPressure';
EXEC #expect_error N'an empty set of vitals is rejected',
    N'INSERT clinical.Vitals (EncounterId, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, StaffId, StaffId FROM #ids', 547, N'CK_Vitals_AnyMeasurement';
EXEC #expect_error N'vitals marked in error without a reason are rejected',
    N'INSERT clinical.Vitals (EncounterId, PulseBpm, Status, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, 70, ''EnteredInError'', StaffId, StaffId FROM #ids', 547, N'CK_Vitals_ErrorReason';
-- 14_clinical_vitals_detail.sql
EXEC #expect_error N'a respiratory rate above 60 is rejected',
    N'INSERT clinical.Vitals (EncounterId, RespRatePerMin, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, 61, StaffId, StaffId FROM #ids', 547, N'CK_Vitals_RespRate';
EXEC #expect_error N'a respiratory rate below 4 is rejected',
    N'INSERT clinical.Vitals (EncounterId, RespRatePerMin, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, 3, StaffId, StaffId FROM #ids', 547, N'CK_Vitals_RespRate';
EXEC #expect_error N'a blank vitals note is rejected',
    N'INSERT clinical.Vitals (EncounterId, PulseBpm, VitalsNote, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, 70, N''   '', StaffId, StaffId FROM #ids', 547, N'CK_Vitals_Note';
EXEC #expect_error N'a pain score above 10 is rejected',
    N'INSERT clinical.Vitals (EncounterId, PainScore, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, 11, StaffId, StaffId FROM #ids', 547, N'CK_Vitals_Pain';
EXEC #expect_error N'an unknown position is rejected',
    N'INSERT clinical.Vitals (EncounterId, PulseBpm, Position, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, 70, ''Kneeling'', StaffId, StaffId FROM #ids', 547, N'CK_Vitals_Position';
EXEC #expect_error N'a position and note without a measurement are rejected',
    N'INSERT clinical.Vitals (EncounterId, Position, VitalsNote, TakenByStaffUserId, ModifiedByStaffUserId) SELECT EncounterId, ''Sitting'', N''Synthetic'', StaffId, StaffId FROM #ids', 547, N'CK_Vitals_AnyMeasurement';
GO
-- Entries in error stay stored but drop out of the "current" views -------------------------------
INSERT clinical.Vitals (EncounterId, SystolicMmHg, DiastolicMmHg, TakenByStaffUserId, ModifiedByStaffUserId)
SELECT EncounterId, 182, 110, StaffId, StaffId FROM #ids;
UPDATE clinical.Vitals SET Status = 'EnteredInError', ChangeReason = N'recorded on wrong patient'
WHERE EncounterId = (SELECT EncounterId FROM #ids);
IF  (SELECT COUNT(*) FROM clinical.Vitals WHERE EncounterId = (SELECT EncounterId FROM #ids)) = 1
AND NOT EXISTS (SELECT 1 FROM clinical.vw_ValidVitals WHERE EncounterId = (SELECT EncounterId FROM #ids))
    PRINT 'PASS t20 vitals in error are kept but left out of current vitals';
ELSE PRINT 'FAIL t20 vitals in error';

INSERT clinical.EncounterDiagnosis (EncounterId, DiagnosisCode, [Sequence], ModifiedByStaffUserId)
SELECT EncounterId, 'E11.9', 1, StaffId FROM #ids;
EXEC #expect_error N'two active diagnoses cannot share a position',
    N'INSERT clinical.EncounterDiagnosis (EncounterId, DiagnosisCode, [Sequence], ModifiedByStaffUserId) SELECT EncounterId, ''I10'', 1, StaffId FROM #ids', 2601, N'UX_EncounterDiagnosis_ActiveSequence';
UPDATE clinical.EncounterDiagnosis SET Status = 'EnteredInError', ChangeReason = N'wrong code selected'
WHERE EncounterId = (SELECT EncounterId FROM #ids) AND DiagnosisCode = 'E11.9';
INSERT clinical.EncounterDiagnosis (EncounterId, DiagnosisCode, [Sequence], ModifiedByStaffUserId)
SELECT EncounterId, 'I10', 1, StaffId FROM #ids;
IF  (SELECT COUNT(*) FROM clinical.EncounterDiagnosis WHERE EncounterId = (SELECT EncounterId FROM #ids)) = 2
AND (SELECT COUNT(*) FROM clinical.vw_ActiveEncounterDiagnosis WHERE EncounterId = (SELECT EncounterId FROM #ids)) = 1
    PRINT 'PASS t20 a diagnosis in error is kept, hidden from the active list, and frees its position';
ELSE PRINT 'FAIL t20 diagnosis in error';
GO
-- Lists ------------------------------------------------------------------------------------------
INSERT clinical.Allergy (PatientId, Allergen, AllergenType, Reaction, Severity, ModifiedByStaffUserId)
SELECT PatientId, N'Penicillin', 'Drug', N'Hives', 'Moderate', StaffId FROM #ids;
EXEC #expect_error N'a duplicate active allergy is rejected',
    N'INSERT clinical.Allergy (PatientId, Allergen, AllergenType, Reaction, Severity, ModifiedByStaffUserId) SELECT PatientId, N''Penicillin'', ''Drug'', N''Rash'', ''Mild'', StaffId FROM #ids', 2601, N'UX_Allergy_Active';
EXEC #expect_error N'an allergy without a reaction is rejected',
    N'INSERT clinical.Allergy (PatientId, Allergen, AllergenType, Reaction, Severity, ModifiedByStaffUserId) SELECT PatientId, N''Latex'', ''Other'', N'''', ''Mild'', StaffId FROM #ids', 547, N'CK_Allergy_Reaction';
EXEC #expect_error N'a zero dose is rejected',
    N'INSERT clinical.Medication (PatientId, DrugName, DoseAmount, DoseUnit, Route, Frequency, ModifiedByStaffUserId) SELECT PatientId, N''Lisinopril'', 0, ''mg'', ''Oral'', N''daily'', StaffId FROM #ids', 547, N'CK_Medication_Dose';
EXEC #expect_error N'a resolved problem without a resolved date is rejected',
    N'INSERT clinical.Problem (PatientId, DiagnosisCode, Status, ModifiedByStaffUserId) SELECT PatientId, ''I10'', ''Resolved'', StaffId FROM #ids', 547, N'CK_Problem_Resolved';
EXEC #expect_error N'a denied amendment without a reason is rejected',
    N'INSERT clinical.Amendment (PatientId, RequestedOn, RequestedBy, TargetDescription, AmendmentText, Decision, RecordedByStaffUserId) SELECT PatientId, ''20261201'', N''Patient'', N''Visit note'', N''Requested change'', ''Denied'', StaffId FROM #ids', 547, N'CK_Amendment_DenialReason';
GO
-- Nothing referenced can disappear, and history tables can't be edited directly -------------------
EXEC #expect_error N'a patient with an encounter cannot be removed, even by dbo',
    N'DELETE clinical.Patient WHERE PatientId = (SELECT PatientId FROM #ids)', 547, N'FK_';
EXEC #expect_error N'a history table cannot be edited while versioning is on',
    N'DELETE history.Vitals', 13560;
-- Audit ledger -----------------------------------------------------------------------------------
INSERT audit.AuditEvent (EventType, Outcome) VALUES ('View', 'Success');
EXEC #expect_error N'an audit row cannot be updated, even by dbo', N'UPDATE audit.AuditEvent SET Outcome = ''Denied''', 37359;
EXEC #expect_error N'an audit row cannot be deleted, even by dbo', N'DELETE audit.AuditEvent', 37359;
EXEC #expect_error N'an unknown audit event type is rejected',
    N'INSERT audit.AuditEvent (EventType, Outcome) VALUES (''Whatever'', ''Success'')', 547, N'CK_AuditEvent_EventType';
EXEC #expect_error N'a break-glass reason under 10 characters is rejected',
    N'INSERT audit.BreakGlassAccess (StaffUserId, PatientId, Reason, ExpiresAtUtc) VALUES (1, 1, N''urgent'', DATEADD(hour, 4, SYSUTCDATETIME()))', 547, N'CK_BreakGlassAccess_Reason';
GO
