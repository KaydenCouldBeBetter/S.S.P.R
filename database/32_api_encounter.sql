-- Run as deploy, after 30_api_security. Encounters, vitals, notes and diagnosis codes
-- (US-10, US-11, US-17, with decisions D6, D8, D9).
SET NOCOUNT ON;
GO
-- Providers to choose from at check-in.
CREATE OR ALTER PROCEDURE api.usp_Provider_List
    @ActingUserId int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'FrontDesk',
         @Operation = 'Provider_List', @ClientIp = @ClientIp;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @ObjectType = 'ProviderList';
        SELECT id AS StaffUserId, first_name AS FirstName, last_name AS LastName, Credentials
        INTO #result FROM web.StaffUser WHERE RoleCode = 'Provider' AND is_active = 1;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY LastName, FirstName;
END;
GO
-- US-10. Only Front Desk opens an encounter (D7).
CREATE OR ALTER PROCEDURE api.usp_Encounter_CheckIn
    @ActingUserId        int,
    @PatientId           int,
    @ProviderStaffUserId int,
    @ClientIp            varchar(45) = NULL,
    @NewEncounterId      int         = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'FrontDesk',
         @Operation = 'Encounter_CheckIn', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;
    IF EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId AND IsActive = 0)
        THROW 50005, 'This patient record is inactive.', 1;
    IF NOT EXISTS (SELECT 1 FROM web.StaffUser WHERE id = @ProviderStaffUserId AND RoleCode = 'Provider' AND is_active = 1)
        THROW 50006, 'Choose an active provider.', 1;

    -- "Today" means today at the practice, not in UTC.
    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    DECLARE @Today date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE @Zone);

    BEGIN TRANSACTION;
        IF EXISTS (SELECT 1 FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK)
                   WHERE PatientId = @PatientId AND Status NOT IN ('Signed', 'Cancelled')
                     AND CONVERT(date, CheckInAt AT TIME ZONE 'UTC' AT TIME ZONE @Zone) = @Today)
            THROW 50005, 'This patient is already checked in today.', 1;

        INSERT clinical.Encounter (PatientId, ProviderStaffUserId, CheckedInByStaffUserId, ModifiedByStaffUserId)
        VALUES (@PatientId, @ProviderStaffUserId, @ActingUserId, @ActingUserId);
        SET @NewEncounterId = SCOPE_IDENTITY();

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Create', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Encounter', @ObjectId = @NewEncounterId;
    COMMIT TRANSACTION;
END;
GO
-- Encounter headers carry no clinical content, so Front Desk and Billing may read them.
CREATE OR ALTER PROCEDURE api.usp_Encounter_List
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId,
         @AllowedRoles = 'Provider,Nurse,MedicalAssistant,FrontDesk,Billing',
         @Operation = 'Encounter_List', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'EncounterList';

        SELECT e.EncounterId, e.PatientId, e.CheckInAt, e.Status, e.ProviderStaffUserId,
               u.first_name + N' ' + u.last_name AS ProviderName, e.SignedAt
        INTO #result
        FROM clinical.Encounter AS e
        JOIN web.StaffUser AS u ON u.id = e.ProviderStaffUserId
        WHERE e.PatientId = @PatientId;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY CheckInAt DESC;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Encounter_Get
    @ActingUserId int,
    @EncounterId  int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId,
         @AllowedRoles = 'Provider,Nurse,MedicalAssistant,FrontDesk,Billing',
         @Operation = 'Encounter_Get', @ClientIp = @ClientIp;

    DECLARE @PatientId int = (SELECT PatientId FROM clinical.Encounter WHERE EncounterId = @EncounterId);
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Encounter', @ObjectId = @EncounterId;

        SELECT e.EncounterId, e.PatientId, e.CheckInAt, e.Status, e.ProviderStaffUserId,
               u.first_name + N' ' + u.last_name AS ProviderName, e.SignedAt,
               s.first_name + N' ' + s.last_name AS SignedByName
        INTO #result
        FROM clinical.Encounter AS e
        JOIN web.StaffUser AS u ON u.id = e.ProviderStaffUserId
        LEFT JOIN web.StaffUser AS s ON s.id = e.SignedByStaffUserId
        WHERE e.EncounterId = @EncounterId;
    COMMIT TRANSACTION;

    SELECT * FROM #result;
END;
GO
-- Moves an unsigned encounter along. Signing has its own procedure.
CREATE OR ALTER PROCEDURE api.usp_Encounter_SetStatus
    @ActingUserId int,
    @EncounterId  int,
    @NewStatus    varchar(12),
    @ChangeReason nvarchar(200) = NULL,
    @ClientIp     varchar(45)   = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse,MedicalAssistant',
         @Operation = 'Encounter_SetStatus', @ClientIp = @ClientIp;

    IF @NewStatus IS NULL OR @NewStatus NOT IN ('Roomed', 'InProgress', 'Cancelled')
        THROW 50006, 'That status cannot be set here.', 1;

    DECLARE @PatientId int = (SELECT PatientId FROM clinical.Encounter WHERE EncounterId = @EncounterId);
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;
    -- Only a provider starts the provider's part of the visit.
    IF @NewStatus = 'InProgress' AND NOT EXISTS (SELECT 1 FROM web.StaffUser WHERE id = @ActingUserId AND RoleCode = 'Provider')
        EXEC app.usp_Deny @ActingUserId = @ActingUserId, @Operation = 'Encounter_SetStatus',
             @ClientIp = @ClientIp, @PatientId = @PatientId, @ObjectId = @EncounterId;

    DECLARE @Status varchar(12);

    BEGIN TRANSACTION;
        SELECT @Status = Status FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK) WHERE EncounterId = @EncounterId;
        IF NOT (   (@NewStatus = 'Roomed'     AND @Status = 'CheckedIn')
                OR (@NewStatus = 'InProgress' AND @Status IN ('CheckedIn', 'Roomed'))
                OR (@NewStatus = 'Cancelled'  AND @Status IN ('CheckedIn', 'Roomed', 'InProgress')))
            THROW 50005, 'The encounter cannot move to that status from its current one.', 1;

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Encounter', @ObjectId = @EncounterId;

        UPDATE clinical.Encounter
        SET Status = @NewStatus, ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
        WHERE EncounterId = @EncounterId;
    COMMIT TRANSACTION;
END;
GO
-- Front Desk can undo a check-in until care is recorded: no intake, active vitals, note or diagnosis yet.
CREATE OR ALTER PROCEDURE api.usp_Encounter_CancelCheckIn
    @ActingUserId int,
    @PatientId    int,
    @EncounterId  int,
    @ChangeReason nvarchar(200),
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'FrontDesk',
         @Operation = 'Encounter_CancelCheckIn', @ClientIp = @ClientIp;

    IF @ChangeReason IS NULL OR DATALENGTH(@ChangeReason) <> DATALENGTH(RTRIM(@ChangeReason))
        OR @ChangeReason COLLATE Latin1_General_100_BIN2 NOT IN (N'CheckInError', N'PatientLeft', N'Other')
        THROW 50006, 'Choose a check-in cancellation reason.', 1;

    DECLARE @Status varchar(12);
    BEGIN TRANSACTION;
        SELECT @Status = Status FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK)
        WHERE EncounterId = @EncounterId AND PatientId = @PatientId;
        IF @Status IS NULL
            THROW 50003, 'Encounter not found.', 1;
        IF @Status <> 'CheckedIn'
            THROW 50005, 'The encounter cannot move to that status from its current one.', 1;
        -- The web app does not move an encounter out of CheckedIn when care starts, so clinical work already
        -- recorded is the real signal. Those writers lock this same encounter row, so the check is serialized.
        IF EXISTS (SELECT 1 FROM clinical.Encounter WHERE EncounterId = @EncounterId
                   AND (ChiefComplaint IS NOT NULL OR IntakeNotes IS NOT NULL))
            OR EXISTS (SELECT 1 FROM clinical.Vitals WHERE EncounterId = @EncounterId AND Status = 'Active')
            OR EXISTS (SELECT 1 FROM clinical.EncounterNote WHERE EncounterId = @EncounterId)
            OR EXISTS (SELECT 1 FROM clinical.EncounterDiagnosis WHERE EncounterId = @EncounterId AND Status = 'Active')
            THROW 50005, 'The encounter cannot move to that status from its current one.', 1;

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Encounter', @ObjectId = @EncounterId;

        UPDATE clinical.Encounter
        SET Status = 'Cancelled', ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
        WHERE EncounterId = @EncounterId;
    COMMIT TRANSACTION;
END;
GO
-- D8. A covering provider takes over an unsigned encounter, then signs under their own name.
-- History keeps the original provider; the reason is kept with the encounter, not in the audit Detail.
CREATE OR ALTER PROCEDURE api.usp_Encounter_TakeOver
    @ActingUserId int,
    @EncounterId  int,
    @Reason       nvarchar(200),
    @ExpectedProviderStaffUserId int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider',
         @Operation = 'Encounter_TakeOver', @ClientIp = @ClientIp;

    IF @ExpectedProviderStaffUserId IS NULL OR @ExpectedProviderStaffUserId < 1
        THROW 50006, 'Reload the visit before taking it over.', 1;
    SET @Reason = LTRIM(RTRIM(ISNULL(@Reason, N'')));
    IF LEN(@Reason) < 10
        THROW 50006, 'Give a reason of at least 10 characters.', 1;
    DECLARE @PatientId int = (SELECT PatientId FROM clinical.Encounter WHERE EncounterId = @EncounterId);
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;

    DECLARE @Status varchar(12), @Provider int;

    BEGIN TRANSACTION;
        SELECT @Status = Status, @Provider = ProviderStaffUserId
        FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK) WHERE EncounterId = @EncounterId;
        IF @Status IN ('Signed', 'Cancelled')
            THROW 50005, 'Only an unsigned, open encounter can be taken over.', 1;
        IF @Provider <> @ExpectedProviderStaffUserId
            THROW 50004, 'The visit assignment changed. Reload and try again.', 1;
        IF @Provider = @ActingUserId
            THROW 50005, 'This encounter is already assigned to you.', 1;

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'EncounterTakeover', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Encounter', @ObjectId = @EncounterId;

        UPDATE clinical.Encounter
        SET ProviderStaffUserId = @ActingUserId, ModifiedByStaffUserId = @ActingUserId, ChangeReason = @Reason
        WHERE EncounterId = @EncounterId;
    COMMIT TRANSACTION;
END;
GO
-- US-11. @VitalsId NULL records a new set; otherwise it corrects that set, with a reason.
CREATE OR ALTER PROCEDURE api.usp_Vitals_Save
    @ActingUserId  int,
    @EncounterId   int,
    @VitalsId      int           = NULL,
    @SystolicMmHg  smallint      = NULL,
    @DiastolicMmHg smallint      = NULL,
    @PulseBpm      smallint      = NULL,
    @TempF         decimal(4,1)  = NULL,
    @WeightLb      decimal(5,1)  = NULL,
    @HeightIn      decimal(4,1)  = NULL,
    @SpO2Pct       tinyint       = NULL,
    @ChangeReason  nvarchar(200) = NULL,
    @ClientIp      varchar(45)   = NULL,
    @SavedVitalsId int           = NULL OUTPUT,
    -- 14_clinical_vitals_detail.sql. Last, so a caller passing the older parameters by position still works.
    -- Position and the note are wider than their columns so a longer value is refused, not cut short.
    @RespRatePerMin tinyint      = NULL,   -- 4-60
    @PainScore     tinyint       = NULL,   -- 0-10
    @Position      varchar(20)   = NULL,   -- Sitting, Standing or Lying
    @VitalsNote    nvarchar(max) = NULL    -- up to 200 characters
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Nurse,MedicalAssistant',
         @Operation = 'Vitals_Save', @ClientIp = @ClientIp;

    DECLARE @PatientId int = (SELECT PatientId FROM clinical.Encounter WHERE EncounterId = @EncounterId);
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;
    SET @ChangeReason = NULLIF(LTRIM(RTRIM(@ChangeReason)), N'');
    IF @VitalsId IS NOT NULL AND @ChangeReason IS NULL
        THROW 50006, 'A correction needs a reason.', 1;
    SET @VitalsNote = NULLIF(LTRIM(RTRIM(@VitalsNote)), N'');
    IF DATALENGTH(@VitalsNote) > 400
        THROW 50006, 'The vitals note is limited to 200 characters.', 1;
    IF @Position IS NOT NULL AND @Position NOT IN ('Sitting', 'Standing', 'Lying')
        THROW 50006, 'Choose sitting, standing or lying.', 1;

    DECLARE @Status varchar(12), @Event varchar(24) = CASE WHEN @VitalsId IS NULL THEN 'Create' ELSE 'Update' END;

    BEGIN TRANSACTION;
        SELECT @Status = Status FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK) WHERE EncounterId = @EncounterId;
        IF @Status IN ('Signed', 'Cancelled')
            THROW 50005, 'Vitals cannot be added or changed on a signed or cancelled encounter.', 1;
        IF @VitalsId IS NULL
        BEGIN
            INSERT clinical.Vitals (EncounterId, SystolicMmHg, DiastolicMmHg, PulseBpm, TempF, WeightLb, HeightIn, SpO2Pct,
                                    RespRatePerMin, PainScore, Position, VitalsNote,
                                    TakenByStaffUserId, ModifiedByStaffUserId)
            VALUES (@EncounterId, @SystolicMmHg, @DiastolicMmHg, @PulseBpm, @TempF, @WeightLb, @HeightIn, @SpO2Pct,
                    @RespRatePerMin, @PainScore, @Position, @VitalsNote,
                    @ActingUserId, @ActingUserId);
            SET @SavedVitalsId = SCOPE_IDENTITY();
        END
        ELSE
        BEGIN
            UPDATE clinical.Vitals
            SET SystolicMmHg = @SystolicMmHg, DiastolicMmHg = @DiastolicMmHg, PulseBpm = @PulseBpm, TempF = @TempF,
                WeightLb = @WeightLb, HeightIn = @HeightIn, SpO2Pct = @SpO2Pct,
                RespRatePerMin = @RespRatePerMin, PainScore = @PainScore, Position = @Position, VitalsNote = @VitalsNote,
                ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
            WHERE VitalsId = @VitalsId AND EncounterId = @EncounterId AND Status = 'Active';
            IF @@ROWCOUNT = 0
                THROW 50003, 'Vitals entry not found.', 1;
            SET @SavedVitalsId = @VitalsId;
        END;
        -- Written after the change so a new entry's ID is recorded; both commit together or not at all.
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = @Event, @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Vitals', @ObjectId = @SavedVitalsId;
    COMMIT TRANSACTION;
END;
GO
-- D6. A reading on the wrong patient is marked, not removed. Allowed even after signing.
CREATE OR ALTER PROCEDURE api.usp_Vitals_MarkError
    @ActingUserId int,
    @VitalsId     int,
    @Reason       nvarchar(200),
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Nurse,MedicalAssistant',
         @Operation = 'Vitals_MarkError', @ClientIp = @ClientIp;

    SET @Reason = NULLIF(LTRIM(RTRIM(@Reason)), N'');
    IF @Reason IS NULL
        THROW 50006, 'Say why this entry is wrong.', 1;

    DECLARE @PatientId int = (SELECT e.PatientId FROM clinical.Vitals AS v
                              JOIN clinical.Encounter AS e ON e.EncounterId = v.EncounterId
                              WHERE v.VitalsId = @VitalsId);
    IF @PatientId IS NULL
        THROW 50003, 'Vitals entry not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Vitals', @ObjectId = @VitalsId;
        UPDATE clinical.Vitals
        SET Status = 'EnteredInError', ModifiedByStaffUserId = @ActingUserId, ChangeReason = @Reason
        WHERE VitalsId = @VitalsId AND Status = 'Active';
        IF @@ROWCOUNT = 0
            THROW 50005, 'This entry is already marked as entered in error.', 1;
    COMMIT TRANSACTION;
END;
GO
-- Every set of vitals, including those in error, so they can be shown under "Corrections".
CREATE OR ALTER PROCEDURE api.usp_Vitals_List
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse,MedicalAssistant',
         @Operation = 'Vitals_List', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Vitals';

        SELECT v.VitalsId, v.EncounterId, v.TakenAt, v.SystolicMmHg, v.DiastolicMmHg, v.PulseBpm, v.TempF,
               v.WeightLb, v.HeightIn, v.SpO2Pct, v.RespRatePerMin, v.PainScore, v.Position, v.VitalsNote,
               v.Status, v.ChangeReason,
               m.first_name + N' ' + m.last_name AS LastChangedBy, v.ValidFrom AS LastChangedAtUtc
        INTO #result
        FROM clinical.Vitals AS v
        JOIN clinical.Encounter AS e ON e.EncounterId = v.EncounterId
        JOIN web.StaffUser AS m ON m.id = v.ModifiedByStaffUserId
        WHERE e.PatientId = @PatientId;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY TakenAt DESC, VitalsId DESC;
END;
GO
-- US-17, D8, D9. Only the assigned provider writes. @RowVer is NULL for the first save.
CREATE OR ALTER PROCEDURE api.usp_Note_Save
    @ActingUserId int,
    @EncounterId  int,
    @NoteText     nvarchar(max) = NULL,
    @Assessment   nvarchar(max) = NULL,
    @PlanText     nvarchar(max) = NULL,
    @RowVer       binary(8)     = NULL,
    @ClientIp     varchar(45)   = NULL,
    @NewRowVer    binary(8)     = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider',
         @Operation = 'Note_Save', @ClientIp = @ClientIp;

    DECLARE @PatientId int, @Provider int, @Status varchar(12), @Exists bit = 0;
    SELECT @PatientId = PatientId, @Provider = ProviderStaffUserId
    FROM clinical.Encounter WHERE EncounterId = @EncounterId;
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;
    IF @Provider <> @ActingUserId
        EXEC app.usp_Deny @ActingUserId = @ActingUserId, @Operation = 'Note_Save',
             @ClientIp = @ClientIp, @PatientId = @PatientId, @ObjectId = @EncounterId;

    DECLARE @Event varchar(24);

    BEGIN TRANSACTION;
        SELECT @Status = Status, @Provider = ProviderStaffUserId
        FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK) WHERE EncounterId = @EncounterId;
        IF @Provider <> @ActingUserId
            THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;
        IF @Status IN ('Signed', 'Cancelled')
            THROW 50005, 'A signed or cancelled encounter note cannot be changed. Add an addendum to a signed one.', 1;

        IF EXISTS (SELECT 1 FROM clinical.EncounterNote WHERE EncounterId = @EncounterId)
            SET @Exists = 1;
        SET @Event = CASE WHEN @Exists = 1 THEN 'Update' ELSE 'Create' END;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = @Event, @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'EncounterNote', @ObjectId = @EncounterId;

        IF @Exists = 1
        BEGIN
            UPDATE clinical.EncounterNote
            SET NoteText = @NoteText, Assessment = @Assessment, PlanText = @PlanText, ModifiedByStaffUserId = @ActingUserId
            WHERE EncounterId = @EncounterId AND RowVer = @RowVer;
            IF @@ROWCOUNT = 0
                THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;
        END
        ELSE
        BEGIN
            IF @RowVer IS NOT NULL
                THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;
            INSERT clinical.EncounterNote (EncounterId, NoteText, Assessment, PlanText, ModifiedByStaffUserId)
            VALUES (@EncounterId, @NoteText, @Assessment, @PlanText, @ActingUserId);
        END;

        SELECT @NewRowVer = RowVer FROM clinical.EncounterNote WHERE EncounterId = @EncounterId;
    COMMIT TRANSACTION;
END;
GO
-- US-17. Signing locks the note. @NoteRowVer is the version the provider read, so nobody signs unseen text.
CREATE OR ALTER PROCEDURE api.usp_Encounter_Sign
    @ActingUserId int,
    @EncounterId  int,
    @NoteRowVer   binary(8),
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider',
         @Operation = 'Encounter_Sign', @ClientIp = @ClientIp;

    DECLARE @PatientId int, @Provider int, @Status varchar(12);
    SELECT @PatientId = PatientId, @Provider = ProviderStaffUserId
    FROM clinical.Encounter WHERE EncounterId = @EncounterId;
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;
    IF @Provider <> @ActingUserId
        EXEC app.usp_Deny @ActingUserId = @ActingUserId, @Operation = 'Encounter_Sign',
             @ClientIp = @ClientIp, @PatientId = @PatientId, @ObjectId = @EncounterId;

    BEGIN TRANSACTION;
        SELECT @Status = Status, @Provider = ProviderStaffUserId
        FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK) WHERE EncounterId = @EncounterId;
        IF @Provider <> @ActingUserId
            THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;
        IF @Status IN ('Signed', 'Cancelled')
            THROW 50005, 'This encounter is already signed or cancelled.', 1;
        IF NOT EXISTS (SELECT 1 FROM clinical.EncounterNote
                       WHERE EncounterId = @EncounterId AND LEN(ISNULL(NoteText, N'')) > 0)
            THROW 50005, 'Write the visit note before signing.', 1;
        IF NOT EXISTS (SELECT 1 FROM clinical.EncounterNote WITH (UPDLOCK, HOLDLOCK)
                       WHERE EncounterId = @EncounterId AND RowVer = @NoteRowVer)
            THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'EncounterSignature', @ObjectId = @EncounterId;

        UPDATE clinical.Encounter
        SET Status = 'Signed', SignedAt = SYSUTCDATETIME(), SignedByStaffUserId = @ActingUserId,
            ModifiedByStaffUserId = @ActingUserId, ChangeReason = NULL
        WHERE EncounterId = @EncounterId;
    COMMIT TRANSACTION;
END;
GO
-- Result sets: note, addenda, diagnoses (including those in error, for "Corrections").
CREATE OR ALTER PROCEDURE api.usp_Note_Get
    @ActingUserId int,
    @EncounterId  int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse',
         @Operation = 'Note_Get', @ClientIp = @ClientIp;

    DECLARE @PatientId int = (SELECT PatientId FROM clinical.Encounter WHERE EncounterId = @EncounterId);
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'EncounterNote', @ObjectId = @EncounterId;

        SELECT e.EncounterId, e.Status, e.ProviderStaffUserId, e.CheckInAt, e.SignedAt,
               n.NoteText, n.Assessment, n.PlanText, CONVERT(binary(8), n.RowVer) AS RowVer
        INTO #note
        FROM clinical.Encounter AS e
        LEFT JOIN clinical.EncounterNote AS n ON n.EncounterId = e.EncounterId
        WHERE e.EncounterId = @EncounterId;

        SELECT a.AddendumId, a.AddendumText, a.CreatedAtUtc, u.first_name + N' ' + u.last_name AS CreatedBy
        INTO #addenda
        FROM clinical.EncounterAddendum AS a
        JOIN web.StaffUser AS u ON u.id = a.CreatedByStaffUserId
        WHERE a.EncounterId = @EncounterId;

        SELECT x.DiagnosisCode, d.Description, x.[Sequence], x.Status, x.ChangeReason,
               u.first_name + N' ' + u.last_name AS LastChangedBy, x.ValidFrom AS LastChangedAtUtc
        INTO #diagnoses
        FROM clinical.EncounterDiagnosis AS x
        JOIN ref.DiagnosisCode AS d ON d.Code = x.DiagnosisCode
        JOIN web.StaffUser AS u ON u.id = x.ModifiedByStaffUserId
        WHERE x.EncounterId = @EncounterId;
    COMMIT TRANSACTION;

    SELECT * FROM #note;
    SELECT * FROM #addenda ORDER BY CreatedAtUtc, AddendumId;
    SELECT * FROM #diagnoses ORDER BY Status, [Sequence];
END;
GO
-- Any provider may add an addendum to a signed encounter; the note itself stays unchanged.
CREATE OR ALTER PROCEDURE api.usp_Addendum_Add
    @ActingUserId  int,
    @EncounterId   int,
    @AddendumText  nvarchar(4000),
    @ClientIp      varchar(45) = NULL,
    @NewAddendumId int         = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider',
         @Operation = 'Addendum_Add', @ClientIp = @ClientIp;

    IF LEN(LTRIM(RTRIM(ISNULL(@AddendumText, N'')))) = 0
        THROW 50006, 'The addendum is empty.', 1;
    DECLARE @PatientId int, @Status varchar(12);
    SELECT @PatientId = PatientId, @Status = Status FROM clinical.Encounter WHERE EncounterId = @EncounterId;
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;
    IF @Status <> 'Signed'
        THROW 50005, 'Addenda are for signed encounters.', 1;

    BEGIN TRANSACTION;
        INSERT clinical.EncounterAddendum (EncounterId, AddendumText, CreatedByStaffUserId)
        VALUES (@EncounterId, @AddendumText, @ActingUserId);
        SET @NewAddendumId = SCOPE_IDENTITY();
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Create', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'EncounterAddendum', @ObjectId = @NewAddendumId;
    COMMIT TRANSACTION;
END;
GO
-- Adds a code, moves it, or restores one marked in error.
-- D8: before signing, only the assigned provider; after signing, any provider (billing gaps, RPT-4).
CREATE OR ALTER PROCEDURE api.usp_EncounterDiagnosis_Save
    @ActingUserId  int,
    @EncounterId   int,
    @DiagnosisCode varchar(8),
    @Sequence      tinyint,
    @ChangeReason  nvarchar(200) = NULL,
    @ClientIp      varchar(45)   = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider',
         @Operation = 'EncounterDiagnosis_Save', @ClientIp = @ClientIp;

    DECLARE @PatientId int, @Provider int, @Status varchar(12);
    SELECT @PatientId = PatientId, @Provider = ProviderStaffUserId, @Status = Status
    FROM clinical.Encounter WHERE EncounterId = @EncounterId;
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;
    IF @Status <> 'Signed' AND @Provider <> @ActingUserId
        EXEC app.usp_Deny @ActingUserId = @ActingUserId, @Operation = 'EncounterDiagnosis_Save',
             @ClientIp = @ClientIp, @PatientId = @PatientId, @ObjectId = @EncounterId;
    IF NOT EXISTS (SELECT 1 FROM ref.DiagnosisCode WHERE Code = @DiagnosisCode AND IsActive = 1)
        THROW 50006, 'Choose a diagnosis code from the list.', 1;
    IF @Sequence IS NULL OR @Sequence NOT BETWEEN 1 AND 12
        THROW 50006, 'The position must be from 1 to 12.', 1;

    DECLARE @Exists bit = 0, @Event varchar(24);

    BEGIN TRANSACTION;
        SELECT @Status = Status, @Provider = ProviderStaffUserId
        FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK) WHERE EncounterId = @EncounterId;
        IF @Status = 'Cancelled'
            THROW 50005, 'This encounter was cancelled.', 1;
        IF @Status <> 'Signed' AND @Provider <> @ActingUserId
            THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;
        IF @Status = 'Signed'
        BEGIN
            DECLARE @ReasonWhitespace nvarchar(7) = N' ' + NCHAR(9) + NCHAR(10) + NCHAR(11) + NCHAR(12) + NCHAR(13) + NCHAR(160);
            SET @ChangeReason = NULLIF(TRIM(@ReasonWhitespace FROM @ChangeReason), N'');
            IF @ChangeReason IS NULL
                THROW 50006, 'Enter a reason for changing a signed visit diagnosis.', 1;
        END;
        IF EXISTS (SELECT 1 FROM clinical.EncounterDiagnosis
                   WHERE EncounterId = @EncounterId AND [Sequence] = @Sequence AND Status = 'Active'
                     AND DiagnosisCode <> @DiagnosisCode)
            THROW 50005, 'Another diagnosis already has that position.', 1;

        IF EXISTS (SELECT 1 FROM clinical.EncounterDiagnosis WHERE EncounterId = @EncounterId AND DiagnosisCode = @DiagnosisCode)
            SET @Exists = 1;
        SET @Event = CASE WHEN @Exists = 1 THEN 'Update' ELSE 'Create' END;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = @Event, @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'EncounterDiagnosis', @ObjectId = @EncounterId;

        IF @Exists = 1
            UPDATE clinical.EncounterDiagnosis
            SET [Sequence] = @Sequence, Status = 'Active', ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
            WHERE EncounterId = @EncounterId AND DiagnosisCode = @DiagnosisCode;
        ELSE
            INSERT clinical.EncounterDiagnosis (EncounterId, DiagnosisCode, [Sequence], ModifiedByStaffUserId, ChangeReason)
            VALUES (@EncounterId, @DiagnosisCode, @Sequence, @ActingUserId, @ChangeReason);
    COMMIT TRANSACTION;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_EncounterDiagnosis_MarkError
    @ActingUserId  int,
    @EncounterId   int,
    @DiagnosisCode varchar(8),
    @Reason        nvarchar(200),
    @ClientIp      varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider',
         @Operation = 'EncounterDiagnosis_MarkError', @ClientIp = @ClientIp;

    SET @Reason = NULLIF(LTRIM(RTRIM(@Reason)), N'');
    IF @Reason IS NULL
        THROW 50006, 'Say why this entry is wrong.', 1;
    DECLARE @PatientId int, @Provider int, @Status varchar(12);
    SELECT @PatientId = PatientId, @Provider = ProviderStaffUserId, @Status = Status
    FROM clinical.Encounter WHERE EncounterId = @EncounterId;
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;
    IF @Status <> 'Signed' AND @Provider <> @ActingUserId
        EXEC app.usp_Deny @ActingUserId = @ActingUserId, @Operation = 'EncounterDiagnosis_MarkError',
             @ClientIp = @ClientIp, @PatientId = @PatientId, @ObjectId = @EncounterId;

    BEGIN TRANSACTION;
        SELECT @Status = Status, @Provider = ProviderStaffUserId
        FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK) WHERE EncounterId = @EncounterId;
        IF @Status <> 'Signed' AND @Provider <> @ActingUserId
            THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'EncounterDiagnosis', @ObjectId = @EncounterId;
        UPDATE clinical.EncounterDiagnosis
        SET Status = 'EnteredInError', ModifiedByStaffUserId = @ActingUserId, ChangeReason = @Reason
        WHERE EncounterId = @EncounterId AND DiagnosisCode = @DiagnosisCode AND Status = 'Active';
        IF @@ROWCOUNT = 0
            THROW 50005, 'There is no active entry for that code.', 1;
    COMMIT TRANSACTION;
END;
GO
