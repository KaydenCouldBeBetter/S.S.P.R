-- Run as deploy. The checks every procedure shares, security-event logging, and break-glass.
--
-- Error numbers used by all procedures (messages never contain patient data):
--   50001 access denied          50004 the record changed since it was read
--   50002 caller has a transaction  50005 not allowed in the record's current state
--   50003 not found              50006 missing or invalid input
--
-- Pattern for every api procedure:
--   1. app.usp_RequireActor: no caller transaction; user exists, is active, role matches the connection.
--   2. Any further authorization check, with app.usp_Deny (its row commits on its own).
--   3. One transaction: write the audit row first, then read or change data. Reads go into temp tables.
--      Where the row records a new entry's ID or a result count, it follows that step, in the same
--      transaction, so neither can exist without the other.
--   4. COMMIT, then return results, so nothing is sent before its audit row is permanent.
SET NOCOUNT ON;
GO
-- Writes one audit row with the user's name and role as they are right now. Internal: no grants.
CREATE OR ALTER PROCEDURE app.usp_WriteAudit
    @ActingUserId int,
    @EventType    varchar(24),
    @ClientIp     varchar(45),
    @PatientId    int           = NULL,
    @ObjectType   varchar(30)   = NULL,
    @ObjectId     bigint        = NULL,
    @Detail       nvarchar(400) = NULL,
    @Outcome      varchar(8)    = 'Success'
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @Username nvarchar(150), @RoleCode varchar(20);
    SELECT @Username = username, @RoleCode = RoleCode FROM web.StaffUser WHERE id = @ActingUserId;

    INSERT audit.AuditEvent (StaffUserId, Username, RoleCode, EventType, PatientId, ObjectType, ObjectId, Outcome, Detail, ClientIp)
    VALUES (@ActingUserId, @Username, @RoleCode, @EventType, @PatientId, @ObjectType, @ObjectId, @Outcome, @Detail, @ClientIp);
END;
GO
-- Records a refused attempt and raises 50001. Call it outside any transaction so the row stays.
CREATE OR ALTER PROCEDURE app.usp_Deny
    @ActingUserId int,
    @Operation    varchar(30),
    @ClientIp     varchar(45),
    @PatientId    int    = NULL,
    @ObjectId     bigint = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'AccessDenied', @ClientIp = @ClientIp,
         @PatientId = @PatientId, @ObjectType = @Operation, @ObjectId = @ObjectId, @Outcome = 'Denied';
    THROW 50001, 'Access denied.', 1;
END;
GO
-- First call in every api and rpt procedure. Internal: no grants.
CREATE OR ALTER PROCEDURE app.usp_RequireActor
    @ActingUserId int,
    @AllowedRoles varchar(200),     -- comma-separated RoleCode values
    @Operation    varchar(30),
    @ClientIp     varchar(45)
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;

    -- Inside a caller's transaction a rollback would erase audit rows, so refuse outright.
    IF @@TRANCOUNT > 0
        THROW 50002, 'api procedures must not be called inside a transaction.', 1;

    -- IS_ROLEMEMBER asks about the database user making the call, so a request sent down the
    -- wrong connection fails even though the staff member is genuine.
    IF NOT EXISTS (
        SELECT 1 FROM web.StaffUser AS u
        WHERE u.id = @ActingUserId
          AND u.is_active = 1
          AND CHARINDEX(',' + u.RoleCode + ',', ',' + @AllowedRoles + ',') > 0
          AND IS_ROLEMEMBER(CASE u.RoleCode
                  WHEN 'Provider'         THEN 'role_provider'
                  WHEN 'Nurse'            THEN 'role_nurse'
                  WHEN 'MedicalAssistant' THEN 'role_ma'
                  WHEN 'FrontDesk'        THEN 'role_frontdesk'
                  WHEN 'Billing'          THEN 'role_billing'
                  WHEN 'PracticeManager'  THEN 'role_manager'
                  WHEN 'SystemAdmin'      THEN 'role_sysadmin'
              END) = 1)
        EXEC app.usp_Deny @ActingUserId = @ActingUserId, @Operation = @Operation, @ClientIp = @ClientIp;
END;
GO
-- Sign-in and account events from Django (web_app). Only these event types, and no free text,
-- so the web connection can't forge a chart view or put patient data in the log.
-- Not refused inside a transaction: Django raises some of these within its own.
CREATE OR ALTER PROCEDURE audit.usp_LogSecurityEvent
    @EventType   varchar(24),
    @Outcome     varchar(8),
    @StaffUserId int           = NULL,
    @Username    nvarchar(150) = NULL,  -- the attempted name when there is no matching user
    @PatientId   int           = NULL,  -- AccessDenied only
    @ObjectType  varchar(30)   = NULL,
    @ObjectId    bigint        = NULL,
    @ClientIp    varchar(45)   = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;

    IF @EventType IS NULL OR @EventType NOT IN ('SignIn', 'SignInFailed', 'Lockout', 'SignOut', 'MfaEnrolled',
            'AccountCreated', 'AccountDisabled', 'AccountChanged', 'PasswordReset', 'AccessDenied')
        THROW 50006, 'That event type cannot be logged here.', 1;
    IF @PatientId IS NOT NULL AND @EventType <> 'AccessDenied'
        THROW 50006, 'A patient may be named only on an access denial.', 1;

    DECLARE @Name nvarchar(150), @RoleCode varchar(20);
    SELECT @Name = username, @RoleCode = RoleCode FROM web.StaffUser WHERE id = @StaffUserId;

    INSERT audit.AuditEvent (StaffUserId, Username, RoleCode, EventType, PatientId, ObjectType, ObjectId, Outcome, ClientIp)
    VALUES (@StaffUserId, ISNULL(@Name, @Username), @RoleCode, @EventType, @PatientId, @ObjectType, @ObjectId, @Outcome, @ClientIp);
END;
GO
-- Emergency access (US-20, 45 CFR 164.312(a)(2)(ii)). The app keeps @BreakGlassId in the session.
CREATE OR ALTER PROCEDURE api.usp_BreakGlass_Start
    @ActingUserId int,
    @PatientId    int,
    @Reason       nvarchar(400),
    @ClientIp     varchar(45) = NULL,
    @BreakGlassId bigint      = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Nurse,MedicalAssistant',
         @Operation = 'BreakGlass_Start', @ClientIp = @ClientIp;

    IF LEN(LTRIM(RTRIM(ISNULL(@Reason, N'')))) < 10
        THROW 50006, 'Give a reason of at least 10 characters.', 1;
    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    DECLARE @Now datetime2(0) = SYSUTCDATETIME();

    BEGIN TRANSACTION;
        -- The break-glass ledger row is itself an audit record, and holds the reason.
        INSERT audit.BreakGlassAccess (StaffUserId, PatientId, Reason, StartedAtUtc, ExpiresAtUtc)
        VALUES (@ActingUserId, @PatientId, LTRIM(RTRIM(@Reason)), @Now, DATEADD(hour, 4, @Now));
        SET @BreakGlassId = SCOPE_IDENTITY();
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'BreakGlass', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'BreakGlassAccess', @ObjectId = @BreakGlassId;
    COMMIT TRANSACTION;
END;
GO
-- Provider-level read of one chart, only with this user's unexpired break-glass entry for this patient.
-- Result sets: patient, problems, medications, allergies, vitals, encounters with notes,
-- addenda, diagnoses, amendments.
CREATE OR ALTER PROCEDURE api.usp_BreakGlass_GetChart
    @ActingUserId int,
    @PatientId    int,
    @BreakGlassId bigint,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Nurse,MedicalAssistant',
         @Operation = 'BreakGlass_GetChart', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM audit.BreakGlassAccess
                   WHERE BreakGlassId = @BreakGlassId AND StaffUserId = @ActingUserId
                     AND PatientId = @PatientId AND ExpiresAtUtc > SYSUTCDATETIME())
        EXEC app.usp_Deny @ActingUserId = @ActingUserId, @Operation = 'BreakGlass_GetChart',
             @ClientIp = @ClientIp, @PatientId = @PatientId, @ObjectId = @BreakGlassId;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'BreakGlassChart', @ObjectId = @BreakGlassId;

        SELECT PatientId, MRN, FirstName, MiddleName, LastName, DateOfBirth, SexAtBirth, Phone
        INTO #patient FROM clinical.Patient WHERE PatientId = @PatientId;
        SELECT ProblemId, DiagnosisCode, Description, Comment, OnsetDate
        INTO #problems FROM clinical.vw_ActiveProblem WHERE PatientId = @PatientId;
        SELECT MedicationId, DrugName, DoseAmount, DoseUnit, Route, Frequency, StartDate, LastChangedAtUtc, LastChangedBy
        INTO #medications FROM clinical.vw_ActiveMedication WHERE PatientId = @PatientId;
        SELECT AllergyId, Allergen, AllergenType, Reaction, Severity, OnsetDate
        INTO #allergies FROM clinical.vw_ActiveAllergy WHERE PatientId = @PatientId;
        SELECT VitalsId, EncounterId, TakenAt, SystolicMmHg, DiastolicMmHg, PulseBpm, TempF, WeightLb, HeightIn, SpO2Pct,
               RespRatePerMin, PainScore
        INTO #vitals FROM clinical.vw_ValidVitals WHERE PatientId = @PatientId;
        SELECT e.EncounterId, e.CheckInAt, e.Status, e.SignedAt, n.NoteText, n.Assessment, n.PlanText
        INTO #encounters
        FROM clinical.Encounter AS e
        LEFT JOIN clinical.EncounterNote AS n ON n.EncounterId = e.EncounterId
        WHERE e.PatientId = @PatientId;
        SELECT a.AddendumId, a.EncounterId, a.AddendumText, a.CreatedAtUtc
        INTO #addenda
        FROM clinical.EncounterAddendum AS a
        JOIN clinical.Encounter AS e ON e.EncounterId = a.EncounterId
        WHERE e.PatientId = @PatientId;
        SELECT x.EncounterId, x.DiagnosisCode, x.[Sequence], x.Description
        INTO #diagnoses
        FROM clinical.vw_ActiveEncounterDiagnosis AS x
        JOIN clinical.Encounter AS e ON e.EncounterId = x.EncounterId
        WHERE e.PatientId = @PatientId;
        SELECT AmendmentId, EncounterId, RequestedOn, RequestedBy, TargetDescription, AmendmentText, Decision, DenialReason, RecordedAtUtc
        INTO #amendments FROM clinical.Amendment WHERE PatientId = @PatientId;
    COMMIT TRANSACTION;

    SELECT * FROM #patient;
    SELECT * FROM #problems    ORDER BY OnsetDate;
    SELECT * FROM #medications ORDER BY DrugName;
    SELECT * FROM #allergies   ORDER BY Allergen;
    SELECT * FROM #vitals      ORDER BY TakenAt DESC;
    SELECT * FROM #encounters  ORDER BY CheckInAt DESC;
    SELECT * FROM #addenda     ORDER BY CreatedAtUtc;
    SELECT * FROM #diagnoses   ORDER BY EncounterId, [Sequence];
    SELECT * FROM #amendments  ORDER BY RecordedAtUtc;
END;
GO
