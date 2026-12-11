-- US-21 and US-27. Append amendments independently of the original record and return
-- the practice-day queue with only the columns used to identify and route patients.
-- Enke might ask why results go into temp tables: the audit must commit before rows leave SQL.
SET NOCOUNT ON;
GO
CREATE OR ALTER PROCEDURE api.usp_Amendment_Record
    @ActingUserId     int,
    @PatientId        int,
    @EncounterId      int = NULL,
    @RequestedOn      date,
    @RequestedBy      nvarchar(max),
    @TargetDescription nvarchar(max),
    @AmendmentText    nvarchar(max),
    @Decision         nvarchar(max),
    @DenialReason     nvarchar(max) = NULL,
    @NewAmendmentId   int = NULL OUTPUT,
    @ClientIp         varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider',
         @Operation = 'Amendment_Record', @ClientIp = @ClientIp;

    SET @NewAmendmentId = NULL;
    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;
    IF @EncounterId IS NOT NULL AND NOT EXISTS
        (SELECT 1 FROM clinical.Encounter WHERE EncounterId = @EncounterId AND PatientId = @PatientId)
        THROW 50003, 'Encounter not found for this patient.', 1;

    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    DECLARE @Today date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE @Zone);

    DECLARE @Whitespace nvarchar(8) = N' ' + NCHAR(9) + NCHAR(10) + NCHAR(11) + NCHAR(12) + NCHAR(13) + NCHAR(160);
    SET @RequestedBy = NULLIF(TRIM(@Whitespace FROM @RequestedBy), N'');
    SET @TargetDescription = NULLIF(TRIM(@Whitespace FROM @TargetDescription), N'');
    SET @AmendmentText = NULLIF(TRIM(@Whitespace FROM @AmendmentText), N'');
    SET @Decision = TRIM(@Decision);
    SET @DenialReason = NULLIF(TRIM(@DenialReason), N'');

    IF @RequestedOn IS NULL OR @RequestedOn > @Today
        OR @RequestedBy IS NULL OR DATALENGTH(@RequestedBy) > 200
        OR @TargetDescription IS NULL OR DATALENGTH(@TargetDescription) > 400
        OR @AmendmentText IS NULL OR DATALENGTH(@AmendmentText) > 4000
        OR @Decision IS NULL OR @Decision COLLATE Latin1_General_100_BIN2 NOT IN (N'Accepted', N'Denied')
        THROW 50006, 'Check the amendment request fields.', 1;

    -- Store stable server-controlled codes. The chart translates them to the four CFR grounds.
    IF (@Decision = N'Accepted' AND @DenialReason IS NOT NULL)
        OR (@Decision = N'Denied' AND (@DenialReason IS NULL
            OR @DenialReason COLLATE Latin1_General_100_BIN2 NOT IN
               (N'OutsideOriginator', N'OutsideDesignatedRecordSet', N'UnavailableForInspection', N'AccurateAndComplete')))
        THROW 50006, 'Choose a denial ground only for a denied amendment.', 1;

    BEGIN TRANSACTION;
        INSERT clinical.Amendment (PatientId, EncounterId, RequestedOn, RequestedBy, TargetDescription,
                                   AmendmentText, Decision, DenialReason, RecordedByStaffUserId)
        VALUES (@PatientId, @EncounterId, @RequestedOn, @RequestedBy, @TargetDescription,
                @AmendmentText, @Decision, @DenialReason, @ActingUserId);
        SET @NewAmendmentId = SCOPE_IDENTITY();

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Create', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Amendment', @ObjectId = @NewAmendmentId;
    COMMIT TRANSACTION;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Amendment_List
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse,PracticeManager',
         @Operation = 'Amendment_List', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'AmendmentList';
        SELECT a.AmendmentId, a.EncounterId, a.RequestedOn, a.RequestedBy, a.TargetDescription,
               a.AmendmentText, a.Decision, a.DenialReason, a.RecordedAtUtc,
               u.first_name + N' ' + u.last_name AS RecordedBy
        INTO #result
        FROM clinical.Amendment AS a
        JOIN web.StaffUser AS u ON u.id = a.RecordedByStaffUserId
        WHERE a.PatientId = @PatientId;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY RecordedAtUtc DESC, AmendmentId DESC;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Worklist_List
    @ActingUserId int,
    @MineOnly     bit = 0,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse,MedicalAssistant',
         @Operation = 'Worklist_List', @ClientIp = @ClientIp;

    IF @MineOnly = 1 AND NOT EXISTS
        (SELECT 1 FROM web.StaffUser WHERE id = @ActingUserId AND RoleCode = 'Provider'
                                        AND is_active = 1 AND IS_ROLEMEMBER('role_provider') = 1)
        EXEC app.usp_Deny @ActingUserId = @ActingUserId, @Operation = 'Worklist_List', @ClientIp = @ClientIp;

    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    DECLARE @Now datetime2(7) = SYSUTCDATETIME();
    DECLARE @Today date = CONVERT(date, @Now AT TIME ZONE 'UTC' AT TIME ZONE @Zone);
    DECLARE @FromUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), @Today) AT TIME ZONE @Zone AT TIME ZONE 'UTC');
    DECLARE @ToUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), DATEADD(day, 1, @Today)) AT TIME ZONE @Zone AT TIME ZONE 'UTC');

    BEGIN TRANSACTION;
        SELECT p.PatientId, p.FirstName, p.MiddleName, p.LastName, p.DateOfBirth,
               DATEDIFF(year, p.DateOfBirth, @Today)
                 - CASE WHEN (MONTH(@Today) * 100 + DAY(@Today)) < (MONTH(p.DateOfBirth) * 100 + DAY(p.DateOfBirth))
                        THEN 1 ELSE 0 END AS Age,
               p.MRN, CONVERT(datetime2(0), e.CheckInAt AT TIME ZONE 'UTC' AT TIME ZONE @Zone) AS CheckInLocal,
               CASE WHEN e.Status = 'CheckedIn' THEN
                   CASE WHEN e.CheckInAt > @Now THEN 0 ELSE DATEDIFF(second, e.CheckInAt, @Now) / 60 END
               END AS MinutesWaiting,
               e.Status, CONCAT(u.first_name, N' ', u.last_name, N' ', u.Credentials) AS ProviderName,
               e.CheckInAt, e.EncounterId,
               -- Reason for visit (spec 08 §9.3): the chief complaint recorded at intake, if any. Clinical
               -- roles only; Front Desk can't run this procedure.
               e.ChiefComplaint AS ReasonForVisit
        INTO #result
        FROM clinical.Encounter AS e
        JOIN clinical.Patient AS p ON p.PatientId = e.PatientId
        JOIN web.StaffUser AS u ON u.id = e.ProviderStaffUserId
        WHERE e.CheckInAt >= @FromUtc AND e.CheckInAt < @ToUtc AND e.Status <> 'Cancelled'
          AND (ISNULL(@MineOnly, 0) = 0 OR e.ProviderStaffUserId = @ActingUserId)
        OPTION (RECOMPILE);
        DECLARE @Detail nvarchar(400) = CONCAT(N'rows=', @@ROWCOUNT);
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @ObjectType = 'Worklist', @Detail = @Detail;
    COMMIT TRANSACTION;

    SELECT @Today AS PracticeDate;
    SELECT PatientId, FirstName, MiddleName, LastName, DateOfBirth, Age, MRN, CheckInLocal,
           MinutesWaiting, Status, ProviderName, ReasonForVisit
    FROM #result ORDER BY CASE WHEN Status = 'CheckedIn' THEN 0 ELSE 1 END, CheckInAt, EncounterId;
END;
GO
