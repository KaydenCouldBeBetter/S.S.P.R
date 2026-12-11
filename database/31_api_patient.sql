-- Run as deploy, after 30_api_security. Patients, demographics and insurance (US-07, US-08, US-09).
-- Search text is never written to the audit log: it is names, birth dates and phone numbers.
SET NOCOUNT ON;
GO
-- US-07. Results show name, date of birth and phone only.
CREATE OR ALTER PROCEDURE api.usp_Patient_Search
    @ActingUserId   int,
    @LastNamePrefix nvarchar(60) = NULL,
    @DateOfBirth    date         = NULL,
    @Phone          varchar(10)  = NULL,
    @ClientIp       varchar(45)  = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId,
         @AllowedRoles = 'Provider,Nurse,MedicalAssistant,FrontDesk,Billing',
         @Operation = 'Patient_Search', @ClientIp = @ClientIp;

    SET @LastNamePrefix = NULLIF(LTRIM(RTRIM(@LastNamePrefix)), N'');
    SET @Phone = NULLIF(@Phone, '');
    -- At least one narrow criterion, so nobody can page through the whole patient list.
    IF ISNULL(LEN(@LastNamePrefix), 0) < 2 AND @DateOfBirth IS NULL AND @Phone IS NULL
        THROW 50006, 'Enter at least two letters of the last name, a date of birth, or a phone number.', 1;

    -- Wildcards typed by the user are matched literally.
    DECLARE @Pattern nvarchar(200) = REPLACE(REPLACE(REPLACE(@LastNamePrefix, N'[', N'[[]'), N'%', N'[%]'), N'_', N'[_]') + N'%';
    DECLARE @Detail nvarchar(400);

    BEGIN TRANSACTION;
        SELECT TOP (50) PatientId, FirstName, MiddleName, LastName, DateOfBirth, Phone
        INTO #result
        FROM clinical.Patient
        WHERE (@LastNamePrefix IS NULL OR LastName LIKE @Pattern)
          AND (@DateOfBirth IS NULL OR DateOfBirth = @DateOfBirth)
          AND (@Phone IS NULL OR Phone = @Phone)
        ORDER BY LastName, FirstName, DateOfBirth
        OPTION (RECOMPILE);

        SET @Detail = CONCAT(N'results=', (SELECT COUNT(*) FROM #result));
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Search', @ClientIp = @ClientIp,
             @ObjectType = 'Patient', @Detail = @Detail;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY LastName, FirstName, DateOfBirth;
END;
GO
-- The Practice Manager's narrower lookup, used to pick a patient for access reports: name and birth date only.
CREATE OR ALTER PROCEDURE api.usp_Patient_Lookup
    @ActingUserId   int,
    @LastNamePrefix nvarchar(60) = NULL,
    @DateOfBirth    date         = NULL,
    @ClientIp       varchar(45)  = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'PracticeManager',
         @Operation = 'Patient_Lookup', @ClientIp = @ClientIp;

    SET @LastNamePrefix = NULLIF(LTRIM(RTRIM(@LastNamePrefix)), N'');
    IF ISNULL(LEN(@LastNamePrefix), 0) < 2 AND @DateOfBirth IS NULL
        THROW 50006, 'Enter at least two letters of the last name, or a date of birth.', 1;

    DECLARE @Pattern nvarchar(200) = REPLACE(REPLACE(REPLACE(@LastNamePrefix, N'[', N'[[]'), N'%', N'[%]'), N'_', N'[_]') + N'%';
    DECLARE @Detail nvarchar(400);

    BEGIN TRANSACTION;
        SELECT TOP (50) PatientId, FirstName, MiddleName, LastName, DateOfBirth
        INTO #result
        FROM clinical.Patient
        WHERE (@LastNamePrefix IS NULL OR LastName LIKE @Pattern)
          AND (@DateOfBirth IS NULL OR DateOfBirth = @DateOfBirth)
        ORDER BY LastName, FirstName, DateOfBirth
        OPTION (RECOMPILE);

        SET @Detail = CONCAT(N'results=', (SELECT COUNT(*) FROM #result));
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Search', @ClientIp = @ClientIp,
             @ObjectType = 'PatientLookup', @Detail = @Detail;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY LastName, FirstName, DateOfBirth;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Patient_Get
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
         @Operation = 'Patient_Get', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Patient', @ObjectId = @PatientId;

        SELECT PatientId, MRN, FirstName, MiddleName, LastName, DateOfBirth, SexAtBirth, AddressLine1, AddressLine2,
               City, StateCode, PostalCode, Phone, IsActive, InactiveReason, CONVERT(binary(8), RowVer) AS RowVer
        INTO #result FROM clinical.Patient WHERE PatientId = @PatientId;
    COMMIT TRANSACTION;

    SELECT * FROM #result;
END;
GO
-- US-08. If the new patient resembles an existing one and no override reason is given, nothing is
-- created: the matches come back and @NewPatientId stays NULL.
CREATE OR ALTER PROCEDURE api.usp_Patient_Register
    @ActingUserId   int,
    @FirstName      nvarchar(50),
    @LastName       nvarchar(60),
    @DateOfBirth    date,
    @SexAtBirth     char(1),
    @AddressLine1   nvarchar(100),
    @City           nvarchar(60),
    @StateCode      char(2),
    @PostalCode     varchar(10),
    @Phone          varchar(10),
    @MiddleName     nvarchar(50)  = NULL,
    @AddressLine2   nvarchar(100) = NULL,
    @OverrideReason nvarchar(400) = NULL,
    @ClientIp       varchar(45)   = NULL,
    @NewPatientId   int           = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'FrontDesk',
         @Operation = 'Patient_Register', @ClientIp = @ClientIp;

    SET @NewPatientId = NULL;
    SET @FirstName = LTRIM(RTRIM(@FirstName));
    SET @LastName = LTRIM(RTRIM(@LastName));
    SET @OverrideReason = NULLIF(LTRIM(RTRIM(@OverrideReason)), N'');
    -- The reason goes into audit Detail, which must never hold patient data: only the fixed values the
    -- app offers are accepted (patients/registration.py, RegistrationOverrideReason). The binary
    -- collation makes the match exact, and the audit gets the fixed literal, never the caller's text.
    IF @OverrideReason IS NOT NULL
    BEGIN
        SET @OverrideReason = CASE @OverrideReason COLLATE Latin1_General_BIN2
            WHEN N'Shared household phone' THEN N'Shared household phone'
            WHEN N'Verified distinct patient' THEN N'Verified distinct patient' END;
        IF @OverrideReason IS NULL
            THROW 50006, 'Choose one of the listed override reasons.', 1;
    END;

    DECLARE @Matches int, @Detail nvarchar(400), @LockResult int;

    BEGIN TRANSACTION;
        -- One registration at a time, so two desks can't both miss each other's new patient.
        EXEC @LockResult = sys.sp_getapplock
            @Resource = N'PatientRegister', @LockMode = 'Exclusive', @LockOwner = 'Transaction';
        IF @LockResult < 0
            THROW 50005, 'Registration is temporarily unavailable. Try again.', 1;

        SELECT TOP (20) PatientId, FirstName, MiddleName, LastName, DateOfBirth, Phone
        INTO #matches
        FROM clinical.Patient
        WHERE (DateOfBirth = @DateOfBirth
               AND (SOUNDEX(LastName) = SOUNDEX(@LastName) OR LEFT(LastName, 3) = LEFT(@LastName, 3)))
           OR Phone = @Phone;
        SET @Matches = @@ROWCOUNT;

        IF @Matches > 0 AND @OverrideReason IS NULL
        BEGIN
            -- Showing the matches is itself a search.
            SET @Detail = CONCAT(N'results=', @Matches);
            EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Search', @ClientIp = @ClientIp,
                 @ObjectType = 'DuplicateCheck', @Detail = @Detail;
        END
        ELSE
        BEGIN
            INSERT clinical.Patient (FirstName, MiddleName, LastName, DateOfBirth, SexAtBirth, AddressLine1, AddressLine2,
                                     City, StateCode, PostalCode, Phone, ModifiedByStaffUserId)
            VALUES (@FirstName, @MiddleName, @LastName, @DateOfBirth, @SexAtBirth, @AddressLine1, @AddressLine2,
                    @City, @StateCode, @PostalCode, @Phone, @ActingUserId);
            SET @NewPatientId = SCOPE_IDENTITY();

            IF @Matches > 0
                EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'DuplicateOverride', @ClientIp = @ClientIp,
                     @PatientId = @NewPatientId, @ObjectType = 'Patient', @ObjectId = @NewPatientId, @Detail = @OverrideReason;
            EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Create', @ClientIp = @ClientIp,
                 @PatientId = @NewPatientId, @ObjectType = 'Patient', @ObjectId = @NewPatientId;
        END;
    COMMIT TRANSACTION;

    SELECT * FROM #matches WHERE @NewPatientId IS NULL ORDER BY LastName, FirstName;
END;
GO
-- US-09. Front Desk updates name, address and phone. The old values stay in history.
CREATE OR ALTER PROCEDURE api.usp_Patient_UpdateContact
    @ActingUserId int,
    @PatientId    int,
    @RowVer       binary(8),
    @FirstName    nvarchar(50),
    @LastName     nvarchar(60),
    @AddressLine1 nvarchar(100),
    @City         nvarchar(60),
    @StateCode    char(2),
    @PostalCode   varchar(10),
    @Phone        varchar(10),
    @MiddleName   nvarchar(50)  = NULL,
    @AddressLine2 nvarchar(100) = NULL,
    @ChangeReason nvarchar(200) = NULL,
    @ClientIp     varchar(45)   = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'FrontDesk',
         @Operation = 'Patient_UpdateContact', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Patient', @ObjectId = @PatientId;

        UPDATE clinical.Patient
        SET FirstName = LTRIM(RTRIM(@FirstName)), MiddleName = @MiddleName, LastName = LTRIM(RTRIM(@LastName)),
            AddressLine1 = @AddressLine1, AddressLine2 = @AddressLine2, City = @City, StateCode = @StateCode,
            PostalCode = @PostalCode, Phone = @Phone,
            ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
        WHERE PatientId = @PatientId AND RowVer = @RowVer;
        IF @@ROWCOUNT = 0
            THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;
    COMMIT TRANSACTION;
END;
GO
-- Front Desk can correct identity without widening the contact procedure.
CREATE OR ALTER PROCEDURE api.usp_Patient_CorrectIdentity
    @ActingUserId int,
    @PatientId    int,
    @RowVer       binary(8),
    @ChangeReason nvarchar(200),
    @DateOfBirth  date = NULL,
    @SexAtBirth   nvarchar(20) = NULL,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'FrontDesk',
         @Operation = 'Patient_CorrectIdentity', @ClientIp = @ClientIp;

    IF @ChangeReason IS NULL OR DATALENGTH(@ChangeReason) <> DATALENGTH(RTRIM(@ChangeReason))
        OR @ChangeReason COLLATE Latin1_General_100_BIN2 NOT IN (N'PhotoId', N'InsuranceCard', N'PatientStatement')
        THROW 50006, 'Choose an identity correction reason.', 1;
    IF (@DateOfBirth IS NULL AND @SexAtBirth IS NULL)
        OR @DateOfBirth < CONVERT(date, '19000101') OR @DateOfBirth > CONVERT(date, SYSUTCDATETIME())
        OR (@SexAtBirth IS NOT NULL AND (DATALENGTH(@SexAtBirth) <> 2
            OR @SexAtBirth COLLATE Latin1_General_100_BIN2 NOT IN (N'F', N'M', N'X', N'U')))
        THROW 50006, 'Enter a valid birth date or sex at birth.', 1;

    DECLARE @IsActive bit, @CurrentVersion binary(8);
    BEGIN TRANSACTION;
        SELECT @IsActive = IsActive, @CurrentVersion = RowVer
        FROM clinical.Patient WITH (UPDLOCK, HOLDLOCK) WHERE PatientId = @PatientId;
        IF @IsActive IS NULL
            THROW 50003, 'Patient not found.', 1;
        IF @IsActive = 0
            THROW 50005, 'This patient record is inactive.', 1;
        IF @RowVer IS NULL OR @RowVer <> @CurrentVersion
            THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Patient', @ObjectId = @PatientId;

        UPDATE clinical.Patient
        SET DateOfBirth = COALESCE(@DateOfBirth, DateOfBirth),
            SexAtBirth = COALESCE(@SexAtBirth, SexAtBirth),
            ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
        WHERE PatientId = @PatientId;
    COMMIT TRANSACTION;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Payer_List
    @ActingUserId int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'FrontDesk,Billing',
         @Operation = 'Payer_List', @ClientIp = @ClientIp;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @ObjectType = 'PayerList';
        SELECT PayerId, PayerName, PayerType INTO #result FROM ref.Payer;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY PayerName;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Insurance_List
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'FrontDesk,Billing',
         @Operation = 'Insurance_List', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Insurance';

        SELECT i.InsuranceId, i.PayerId, p.PayerName, i.MemberId, i.GroupNumber, i.SubscriberRelationship,
               i.CoverageRank, i.EffectiveDate, i.EndDate, i.IsActive
        INTO #result
        FROM clinical.PatientInsurance AS i
        JOIN ref.Payer AS p ON p.PayerId = i.PayerId
        WHERE i.PatientId = @PatientId;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY IsActive DESC, CoverageRank;
END;
GO
-- US-09. @InsuranceId NULL adds a plan; otherwise it updates that plan.
CREATE OR ALTER PROCEDURE api.usp_Insurance_Save
    @ActingUserId           int,
    @PatientId              int,
    @PayerId                int,
    @MemberId               varchar(30),
    @SubscriberRelationship varchar(10),
    @CoverageRank           tinyint,
    @EffectiveDate          date,
    @InsuranceId            int           = NULL,
    @GroupNumber            varchar(30)   = NULL,
    @EndDate                date          = NULL,
    @IsActive               bit           = 1,
    @ChangeReason           nvarchar(200) = NULL,
    @ClientIp               varchar(45)   = NULL,
    @SavedInsuranceId       int           = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'FrontDesk',
         @Operation = 'Insurance_Save', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;
    IF @InsuranceId IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clinical.PatientInsurance WHERE InsuranceId = @InsuranceId AND PatientId = @PatientId)
        THROW 50003, 'Insurance entry not found.', 1;
    IF NOT EXISTS (SELECT 1 FROM ref.Payer WHERE PayerId = @PayerId)
        THROW 50006, 'Choose a payer from the list.', 1;
    IF LTRIM(RTRIM(ISNULL(@MemberId, ''))) = ''
        THROW 50006, 'The member ID is required.', 1;

    DECLARE @Event varchar(24) = CASE WHEN @InsuranceId IS NULL THEN 'Create' ELSE 'Update' END;

    BEGIN TRANSACTION;
        -- Checked here so the user gets a clear message instead of an index error that repeats the values.
        IF @IsActive = 1 AND EXISTS (
            SELECT 1 FROM clinical.PatientInsurance WITH (UPDLOCK, HOLDLOCK)
            WHERE PatientId = @PatientId AND CoverageRank = @CoverageRank AND IsActive = 1
              AND InsuranceId <> ISNULL(@InsuranceId, 0))
            THROW 50005, 'There is already an active plan with that coverage rank.', 1;

        IF @InsuranceId IS NULL
        BEGIN
            INSERT clinical.PatientInsurance (PatientId, PayerId, MemberId, GroupNumber, SubscriberRelationship, CoverageRank,
                                              EffectiveDate, EndDate, IsActive, ModifiedByStaffUserId, ChangeReason)
            VALUES (@PatientId, @PayerId, @MemberId, @GroupNumber, @SubscriberRelationship, @CoverageRank,
                    @EffectiveDate, @EndDate, @IsActive, @ActingUserId, @ChangeReason);
            SET @SavedInsuranceId = SCOPE_IDENTITY();
        END
        ELSE
        BEGIN
            UPDATE clinical.PatientInsurance
            SET PayerId = @PayerId, MemberId = @MemberId, GroupNumber = @GroupNumber,
                SubscriberRelationship = @SubscriberRelationship, CoverageRank = @CoverageRank,
                EffectiveDate = @EffectiveDate, EndDate = @EndDate, IsActive = @IsActive,
                ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
            WHERE InsuranceId = @InsuranceId;
            SET @SavedInsuranceId = @InsuranceId;
        END;
        -- Written after the change so a new entry's ID is recorded; both commit together or not at all.
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = @Event, @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Insurance', @ObjectId = @SavedInsuranceId;
    COMMIT TRANSACTION;
END;
GO
