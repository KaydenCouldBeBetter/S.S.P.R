-- Intake uses the existing encounter period start to detect stale forms.
-- Reconciliation flags use their own temporal rows so raising one never edits a clinical list.
-- Enke might ask: Why check the period start after updating intake? The millisecond
-- timestamp must advance, or a later form could accept the same token twice.
SET NOCOUNT ON;
GO
CREATE OR ALTER PROCEDURE api.usp_Intake_Get
    @ActingUserId int,
    @EncounterId  int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'MedicalAssistant,Nurse,Provider',
         @Operation = 'Intake_Get', @ClientIp = @ClientIp;

    DECLARE @PatientId int = (SELECT PatientId FROM clinical.Encounter WHERE EncounterId = @EncounterId);
    IF @PatientId IS NULL
        THROW 50003, 'Encounter not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Encounter', @ObjectId = @EncounterId;

        SELECT EncounterId, PatientId, Status, ChiefComplaint, IntakeNotes, ValidFrom AS RowVersion
        INTO #intake
        FROM clinical.Encounter WHERE EncounterId = @EncounterId;
    COMMIT TRANSACTION;

    SELECT EncounterId, PatientId, Status, ChiefComplaint, IntakeNotes, RowVersion FROM #intake;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Intake_Save
    @ActingUserId   int,
    @EncounterId    int,
    @RowVersion     datetime2(3),
    @ChiefComplaint nvarchar(max),
    @IntakeNotes    nvarchar(max),
    @ChangeReason   nvarchar(max) = NULL,
    @ClientIp       varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'MedicalAssistant,Nurse',
         @Operation = 'Intake_Save', @ClientIp = @ClientIp;

    DECLARE @Whitespace nvarchar(6) = NCHAR(9) + NCHAR(10) + NCHAR(11) + NCHAR(12) + NCHAR(13) + N' ';
    SET @ChiefComplaint = NULLIF(TRIM(@Whitespace FROM @ChiefComplaint COLLATE Latin1_General_100_BIN2), N'');
    SET @IntakeNotes = NULLIF(TRIM(@Whitespace FROM @IntakeNotes COLLATE Latin1_General_100_BIN2), N'');
    SET @ChangeReason = NULLIF(TRIM(@Whitespace FROM @ChangeReason COLLATE Latin1_General_100_BIN2), N'');
    IF @RowVersion IS NULL OR @ChiefComplaint IS NULL OR DATALENGTH(@ChiefComplaint) > 1000
        OR DATALENGTH(@IntakeNotes) > 4000 OR DATALENGTH(@ChangeReason) > 400
        THROW 50006, 'Enter valid intake details.', 1;

    DECLARE @PatientId int, @Status varchar(12), @CurrentVersion datetime2(3);
    DECLARE @Updated TABLE (ValidFrom datetime2(3));

    BEGIN TRANSACTION;
        SELECT @PatientId = PatientId, @Status = Status, @CurrentVersion = ValidFrom
        FROM clinical.Encounter WITH (UPDLOCK, HOLDLOCK) WHERE EncounterId = @EncounterId;

        IF @PatientId IS NULL
            THROW 50003, 'Encounter not found.', 1;
        IF @Status NOT IN ('CheckedIn', 'Roomed')
            THROW 50005, 'Intake can only be saved while rooming is open.', 1;
        IF @CurrentVersion <> @RowVersion
            THROW 50004, 'The encounter changed since it was read.', 1;

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Encounter', @ObjectId = @EncounterId;

        UPDATE clinical.Encounter
        SET ChiefComplaint = @ChiefComplaint, IntakeNotes = @IntakeNotes,
            ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
        OUTPUT inserted.ValidFrom INTO @Updated
        WHERE EncounterId = @EncounterId;

        -- SQL Server uses the transaction start time, rounded to this column's precision.
        IF EXISTS (SELECT 1 FROM @Updated WHERE ValidFrom <= @CurrentVersion)
            THROW 50004, 'The encounter version did not advance. Reload and retry.', 1;
    COMMIT TRANSACTION;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Flag_Raise
    @ActingUserId int,
    @PatientId    int,
    @EncounterId  int = NULL,
    @FlagType     varchar(max),
    @MedicationId int = NULL,
    @AllergyId    int = NULL,
    @Note         nvarchar(max),
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'MedicalAssistant,Nurse,Provider',
         @Operation = 'Flag_Raise', @ClientIp = @ClientIp;

    SET @Note = TRIM(NCHAR(9) + NCHAR(10) + NCHAR(11) + NCHAR(12) + NCHAR(13) + N' ' FROM @Note COLLATE Latin1_General_100_BIN2);
    IF @Note IS NULL OR DATALENGTH(@Note) NOT BETWEEN 2 AND 1000
        THROW 50006, 'Enter a flag note of up to 500 characters.', 1;
    IF @FlagType IS NULL OR @FlagType COLLATE Latin1_General_100_BIN2 NOT IN ('Medication', 'Allergy')
        OR DATALENGTH(@FlagType) <> LEN(@FlagType)
        OR (@FlagType = 'Medication' AND @AllergyId IS NOT NULL)
        OR (@FlagType = 'Allergy' AND @MedicationId IS NOT NULL)
        THROW 50006, 'Choose a flag type and a matching item.', 1;

    DECLARE @FlagId int;

    BEGIN TRANSACTION;
        IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
            THROW 50003, 'Patient not found.', 1;
        IF (@EncounterId IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM clinical.Encounter WHERE EncounterId = @EncounterId AND PatientId = @PatientId))
            OR (@MedicationId IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM clinical.Medication WITH (HOLDLOCK)
                WHERE MedicationId = @MedicationId AND PatientId = @PatientId AND Status = 'Active'))
            OR (@AllergyId IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM clinical.Allergy WITH (HOLDLOCK)
                WHERE AllergyId = @AllergyId AND PatientId = @PatientId AND Status = 'Active'))
            THROW 50006, 'Choose an encounter and an active item for the selected patient.', 1;

        INSERT clinical.ReconciliationFlag
            (PatientId, EncounterId, FlagType, MedicationId, AllergyId, Note, RaisedByStaffUserId, ModifiedByStaffUserId)
        VALUES (@PatientId, @EncounterId, @FlagType, @MedicationId, @AllergyId, @Note, @ActingUserId, @ActingUserId);
        SET @FlagId = SCOPE_IDENTITY();

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Create', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'ReconciliationFlag', @ObjectId = @FlagId;
    COMMIT TRANSACTION;

    SELECT @FlagId AS NewFlagId;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Flag_List
    @ActingUserId    int,
    @PatientId       int,
    @IncludeResolved bit = 0,
    @ClientIp        varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'MedicalAssistant,Nurse,Provider',
         @Operation = 'Flag_List', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'ReconciliationFlag';

        SELECT f.FlagId, f.PatientId, f.EncounterId, f.FlagType, f.MedicationId, f.AllergyId,
               COALESCE(m.DrugName, a.Allergen) AS LinkedItemName, f.Note,
               f.RaisedByStaffUserId, raised.first_name + N' ' + raised.last_name AS RaisedByName, f.RaisedAtUtc,
               f.ResolvedByStaffUserId, resolved.first_name + N' ' + resolved.last_name AS ResolvedByName,
               f.ResolvedAtUtc, f.ResolutionNote
        INTO #flags
        FROM clinical.ReconciliationFlag AS f
        JOIN web.StaffUser AS raised ON raised.id = f.RaisedByStaffUserId
        LEFT JOIN web.StaffUser AS resolved ON resolved.id = f.ResolvedByStaffUserId
        LEFT JOIN clinical.Medication AS m ON m.MedicationId = f.MedicationId AND m.PatientId = f.PatientId
        LEFT JOIN clinical.Allergy AS a ON a.AllergyId = f.AllergyId AND a.PatientId = f.PatientId
        WHERE f.PatientId = @PatientId AND (@IncludeResolved = 1 OR f.ResolvedAtUtc IS NULL);
    COMMIT TRANSACTION;

    SELECT FlagId, PatientId, EncounterId, FlagType, MedicationId, AllergyId, LinkedItemName, Note,
           RaisedByStaffUserId, RaisedByName, RaisedAtUtc, ResolvedByStaffUserId, ResolvedByName,
           ResolvedAtUtc, ResolutionNote
    FROM #flags ORDER BY RaisedAtUtc DESC, FlagId DESC;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Flag_Resolve
    @ActingUserId   int,
    @FlagId         int,
    @ResolutionNote nvarchar(max),
    @ClientIp       varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Nurse,Provider',
         @Operation = 'Flag_Resolve', @ClientIp = @ClientIp;

    SET @ResolutionNote = TRIM(NCHAR(9) + NCHAR(10) + NCHAR(11) + NCHAR(12) + NCHAR(13) + N' ' FROM @ResolutionNote COLLATE Latin1_General_100_BIN2);
    IF @ResolutionNote IS NULL OR DATALENGTH(@ResolutionNote) NOT BETWEEN 2 AND 1000
        THROW 50006, 'Enter a resolution note of up to 500 characters.', 1;

    DECLARE @PatientId int, @ResolvedAtUtc datetime2(0);

    BEGIN TRANSACTION;
        SELECT @PatientId = PatientId, @ResolvedAtUtc = ResolvedAtUtc
        FROM clinical.ReconciliationFlag WITH (UPDLOCK, HOLDLOCK)
        WHERE FlagId = @FlagId;

        IF @PatientId IS NULL
            THROW 50003, 'Flag not found.', 1;
        IF @ResolvedAtUtc IS NOT NULL
            THROW 50005, 'The flag is already resolved.', 1;

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'ReconciliationFlag', @ObjectId = @FlagId;

        UPDATE clinical.ReconciliationFlag
        SET ResolvedAtUtc = SYSUTCDATETIME(), ResolvedByStaffUserId = @ActingUserId,
            ResolutionNote = @ResolutionNote, ModifiedByStaffUserId = @ActingUserId,
            ChangeReason = N'Reconciliation flag resolved'
        WHERE FlagId = @FlagId;
    COMMIT TRANSACTION;
END;
GO
