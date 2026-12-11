-- Run as deploy, after 30_api_security. Medications, allergies, problems, the patient summary
-- and the rooming view (US-14, US-15, US-16, US-18, US-19).
SET NOCOUNT ON;
GO
-- Result sets: medications (all statuses), latest "reviewed with patient" stamp.
CREATE OR ALTER PROCEDURE api.usp_Medication_List
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse,MedicalAssistant',
         @Operation = 'Medication_List', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Medication';

        SELECT m.MedicationId, m.DrugName, m.DoseAmount, m.DoseUnit, m.Route, m.Frequency, m.StartDate, m.EndDate,
               m.Status, m.PrescriberStaffUserId, m.OutsidePrescriber, m.ChangeReason,
               u.first_name + N' ' + u.last_name AS LastChangedBy, m.ValidFrom AS LastChangedAtUtc,
               CONVERT(binary(8), m.RowVer) AS RowVer
        INTO #result
        FROM clinical.Medication AS m
        JOIN web.StaffUser AS u ON u.id = m.ModifiedByStaffUserId
        WHERE m.PatientId = @PatientId;

        SELECT TOP (1) r.ReviewedAtUtc, u.first_name + N' ' + u.last_name AS ReviewedBy
        INTO #review
        FROM clinical.ListReview AS r
        JOIN web.StaffUser AS u ON u.id = r.ReviewedByStaffUserId
        WHERE r.PatientId = @PatientId AND r.ListType = 'Medication'
        ORDER BY r.ReviewedAtUtc DESC, r.ReviewId DESC;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY Status, DrugName;
    SELECT * FROM #review;
END;
GO
-- US-14, US-18. @MedicationId NULL adds one. An update needs a reason and the version that was read.
CREATE OR ALTER PROCEDURE api.usp_Medication_Save
    @ActingUserId          int,
    @PatientId             int,
    @DrugName              nvarchar(200),
    @DoseAmount            decimal(9,3),
    @DoseUnit              varchar(10),
    @Route                 varchar(14),
    @Frequency             nvarchar(50),
    @MedicationId          int           = NULL,
    @StartDate             date          = NULL,
    @EndDate               date          = NULL,
    @Status                varchar(16)   = 'Active',
    @PrescriberStaffUserId int           = NULL,
    @OutsidePrescriber     nvarchar(100) = NULL,
    @ChangeReason          nvarchar(200) = NULL,
    @RowVer                binary(8)     = NULL,
    @ClientIp              varchar(45)   = NULL,
    @SavedMedicationId     int           = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse',
         @Operation = 'Medication_Save', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;
    IF @MedicationId IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clinical.Medication WHERE MedicationId = @MedicationId AND PatientId = @PatientId)
        THROW 50003, 'Medication not found.', 1;
    SET @ChangeReason = NULLIF(LTRIM(RTRIM(@ChangeReason)), N'');
    IF @MedicationId IS NOT NULL AND @ChangeReason IS NULL
        THROW 50006, 'A change to the medication list needs a reason.', 1;
    IF @MedicationId IS NULL AND ISNULL(@Status, '') <> 'Active'
        THROW 50006, 'A new medication starts as active.', 1;
    IF @PrescriberStaffUserId IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM web.StaffUser WHERE id = @PrescriberStaffUserId AND RoleCode = 'Provider')
        THROW 50006, 'The prescriber must be a provider.', 1;
    IF @Status = 'Discontinued' AND @EndDate IS NULL
        SET @EndDate = CONVERT(date, GETUTCDATE());

    DECLARE @Event varchar(24) = CASE WHEN @MedicationId IS NULL THEN 'Create' ELSE 'Update' END;

    BEGIN TRANSACTION;
        IF @MedicationId IS NOT NULL AND EXISTS (
            SELECT 1 FROM clinical.Medication WITH (UPDLOCK, HOLDLOCK) WHERE MedicationId = @MedicationId AND Status = 'EnteredInError')
            THROW 50005, 'An entry marked in error cannot be changed.', 1;

        IF @MedicationId IS NULL
        BEGIN
            INSERT clinical.Medication (PatientId, DrugName, DoseAmount, DoseUnit, Route, Frequency, StartDate, EndDate, Status,
                                        PrescriberStaffUserId, OutsidePrescriber, ModifiedByStaffUserId, ChangeReason)
            VALUES (@PatientId, @DrugName, @DoseAmount, @DoseUnit, @Route, @Frequency, @StartDate, @EndDate, @Status,
                    @PrescriberStaffUserId, @OutsidePrescriber, @ActingUserId, @ChangeReason);
            SET @SavedMedicationId = SCOPE_IDENTITY();
        END
        ELSE
        BEGIN
            UPDATE clinical.Medication
            SET DrugName = @DrugName, DoseAmount = @DoseAmount, DoseUnit = @DoseUnit, Route = @Route, Frequency = @Frequency,
                StartDate = @StartDate, EndDate = @EndDate, Status = @Status,
                PrescriberStaffUserId = @PrescriberStaffUserId, OutsidePrescriber = @OutsidePrescriber,
                ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
            WHERE MedicationId = @MedicationId AND RowVer = @RowVer;
            IF @@ROWCOUNT = 0
                THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;
            SET @SavedMedicationId = @MedicationId;
        END;
        -- Written after the change so a new entry's ID is recorded; both commit together or not at all.
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = @Event, @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Medication', @ObjectId = @SavedMedicationId;
    COMMIT TRANSACTION;
END;
GO
-- US-18. Every version of one medication, with who changed it, when and why.
CREATE OR ALTER PROCEDURE api.usp_Medication_History
    @ActingUserId int,
    @MedicationId int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse,MedicalAssistant',
         @Operation = 'Medication_History', @ClientIp = @ClientIp;

    DECLARE @PatientId int = (SELECT PatientId FROM clinical.Medication WHERE MedicationId = @MedicationId);
    IF @PatientId IS NULL
        THROW 50003, 'Medication not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'MedicationHistory', @ObjectId = @MedicationId;

        SELECT m.DrugName, m.DoseAmount, m.DoseUnit, m.Frequency, m.Status, m.ChangeReason,
               u.first_name + N' ' + u.last_name AS ChangedBy, m.ValidFrom AS ChangedAtUtc
        INTO #result
        FROM clinical.Medication FOR SYSTEM_TIME ALL AS m
        JOIN web.StaffUser AS u ON u.id = m.ModifiedByStaffUserId
        WHERE m.MedicationId = @MedicationId;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY ChangedAtUtc;
END;
GO
-- Result sets: allergies (all statuses), latest "reviewed with patient" stamp.
CREATE OR ALTER PROCEDURE api.usp_Allergy_List
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse,MedicalAssistant',
         @Operation = 'Allergy_List', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Allergy';

        SELECT a.AllergyId, a.Allergen, a.AllergenType, a.Reaction, a.Severity, a.OnsetDate, a.Status, a.ChangeReason,
               u.first_name + N' ' + u.last_name AS LastChangedBy, a.ValidFrom AS LastChangedAtUtc,
               CONVERT(binary(8), a.RowVer) AS RowVer
        INTO #result
        FROM clinical.Allergy AS a
        JOIN web.StaffUser AS u ON u.id = a.ModifiedByStaffUserId
        WHERE a.PatientId = @PatientId;

        SELECT TOP (1) r.ReviewedAtUtc, u.first_name + N' ' + u.last_name AS ReviewedBy
        INTO #review
        FROM clinical.ListReview AS r
        JOIN web.StaffUser AS u ON u.id = r.ReviewedByStaffUserId
        WHERE r.PatientId = @PatientId AND r.ListType = 'Allergy'
        ORDER BY r.ReviewedAtUtc DESC, r.ReviewId DESC;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY Status, Allergen;
    SELECT * FROM #review;
END;
GO
-- US-14, US-15. Reaction and severity are required.
CREATE OR ALTER PROCEDURE api.usp_Allergy_Save
    @ActingUserId   int,
    @PatientId      int,
    @Allergen       nvarchar(100),
    @AllergenType   varchar(14),
    @Reaction       nvarchar(200),
    @Severity       varchar(8),
    @AllergyId      int           = NULL,
    @OnsetDate      date          = NULL,
    @Status         varchar(16)   = 'Active',
    @ChangeReason   nvarchar(200) = NULL,
    @RowVer         binary(8)     = NULL,
    @ClientIp       varchar(45)   = NULL,
    @SavedAllergyId int           = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse',
         @Operation = 'Allergy_Save', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;
    IF @AllergyId IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clinical.Allergy WHERE AllergyId = @AllergyId AND PatientId = @PatientId)
        THROW 50003, 'Allergy not found.', 1;
    SET @Allergen = LTRIM(RTRIM(ISNULL(@Allergen, N'')));
    SET @Reaction = LTRIM(RTRIM(ISNULL(@Reaction, N'')));
    IF @Allergen = N'' OR @Reaction = N''
        THROW 50006, 'The allergen and the reaction are required.', 1;
    SET @ChangeReason = NULLIF(LTRIM(RTRIM(@ChangeReason)), N'');
    IF @AllergyId IS NOT NULL AND @ChangeReason IS NULL
        THROW 50006, 'A change to the allergy list needs a reason.', 1;
    IF @AllergyId IS NULL AND ISNULL(@Status, '') <> 'Active'
        THROW 50006, 'A new allergy starts as active.', 1;

    DECLARE @Event varchar(24) = CASE WHEN @AllergyId IS NULL THEN 'Create' ELSE 'Update' END;

    BEGIN TRANSACTION;
        IF @AllergyId IS NOT NULL AND EXISTS (
            SELECT 1 FROM clinical.Allergy WITH (UPDLOCK, HOLDLOCK) WHERE AllergyId = @AllergyId AND Status = 'EnteredInError')
            THROW 50005, 'An entry marked in error cannot be changed.', 1;
        -- Checked here so the user gets a clear message instead of an index error that repeats the allergen.
        IF @Status = 'Active' AND EXISTS (
            SELECT 1 FROM clinical.Allergy WITH (UPDLOCK, HOLDLOCK)
            WHERE PatientId = @PatientId AND Allergen = @Allergen AND Status = 'Active' AND AllergyId <> ISNULL(@AllergyId, 0))
            THROW 50005, 'That allergy is already on the active list.', 1;

        IF @AllergyId IS NULL
        BEGIN
            INSERT clinical.Allergy (PatientId, Allergen, AllergenType, Reaction, Severity, OnsetDate, Status,
                                     ModifiedByStaffUserId, ChangeReason)
            VALUES (@PatientId, @Allergen, @AllergenType, @Reaction, @Severity, @OnsetDate, @Status, @ActingUserId, @ChangeReason);
            SET @SavedAllergyId = SCOPE_IDENTITY();
        END
        ELSE
        BEGIN
            UPDATE clinical.Allergy
            SET Allergen = @Allergen, AllergenType = @AllergenType, Reaction = @Reaction, Severity = @Severity,
                OnsetDate = @OnsetDate, Status = @Status, ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
            WHERE AllergyId = @AllergyId AND RowVer = @RowVer;
            IF @@ROWCOUNT = 0
                THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;
            SET @SavedAllergyId = @AllergyId;
        END;
        -- Written after the change so a new entry's ID is recorded; both commit together or not at all.
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = @Event, @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Allergy', @ObjectId = @SavedAllergyId;
    COMMIT TRANSACTION;
END;
GO
-- US-14. The "reviewed with patient" stamp.
CREATE OR ALTER PROCEDURE api.usp_ListReview_Add
    @ActingUserId int,
    @PatientId    int,
    @ListType     varchar(10),
    @EncounterId  int         = NULL,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse',
         @Operation = 'ListReview_Add', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;
    IF @EncounterId IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clinical.Encounter WHERE EncounterId = @EncounterId AND PatientId = @PatientId)
        THROW 50003, 'Encounter not found.', 1;
    IF @ListType IS NULL OR @ListType NOT IN ('Medication', 'Allergy')
        THROW 50006, 'Unknown list.', 1;

    DECLARE @Object varchar(30) = @ListType + 'Review', @ReviewId int;

    BEGIN TRANSACTION;
        INSERT clinical.ListReview (PatientId, ListType, EncounterId, ReviewedByStaffUserId)
        VALUES (@PatientId, @ListType, @EncounterId, @ActingUserId);
        SET @ReviewId = SCOPE_IDENTITY();
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Create', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = @Object, @ObjectId = @ReviewId;
    COMMIT TRANSACTION;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_Problem_List
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse,MedicalAssistant',
         @Operation = 'Problem_List', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Problem';

        SELECT p.ProblemId, p.DiagnosisCode, d.Description, p.Comment, p.OnsetDate, p.ResolvedDate, p.Status, p.ChangeReason,
               u.first_name + N' ' + u.last_name AS LastChangedBy, p.ValidFrom AS LastChangedAtUtc,
               CONVERT(binary(8), p.RowVer) AS RowVer
        INTO #result
        FROM clinical.Problem AS p
        JOIN ref.DiagnosisCode AS d ON d.Code = p.DiagnosisCode
        JOIN web.StaffUser AS u ON u.id = p.ModifiedByStaffUserId
        WHERE p.PatientId = @PatientId;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY Status, OnsetDate DESC;
END;
GO
-- US-19. Resolving sets the resolved date; resolved problems leave the active list but stay on record.
CREATE OR ALTER PROCEDURE api.usp_Problem_Save
    @ActingUserId   int,
    @PatientId      int,
    @DiagnosisCode  varchar(8),
    @ProblemId      int           = NULL,
    @Comment        nvarchar(200) = NULL,
    @OnsetDate      date          = NULL,
    @ResolvedDate   date          = NULL,
    @Status         varchar(16)   = 'Active',
    @ChangeReason   nvarchar(200) = NULL,
    @RowVer         binary(8)     = NULL,
    @ClientIp       varchar(45)   = NULL,
    @SavedProblemId int           = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider',
         @Operation = 'Problem_Save', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;
    IF @ProblemId IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clinical.Problem WHERE ProblemId = @ProblemId AND PatientId = @PatientId)
        THROW 50003, 'Problem not found.', 1;
    IF NOT EXISTS (SELECT 1 FROM ref.DiagnosisCode WHERE Code = @DiagnosisCode)
        THROW 50006, 'Choose a diagnosis code from the list.', 1;
    SET @ChangeReason = NULLIF(LTRIM(RTRIM(@ChangeReason)), N'');
    IF @Status = 'EnteredInError' AND @ChangeReason IS NULL
        THROW 50006, 'Say why this entry is wrong.', 1;
    IF @Status = 'Resolved' AND @ResolvedDate IS NULL
        SET @ResolvedDate = CONVERT(date, GETUTCDATE());
    IF ISNULL(@Status, '') <> 'Resolved'
        SET @ResolvedDate = NULL;

    DECLARE @Event varchar(24) = CASE WHEN @ProblemId IS NULL THEN 'Create' ELSE 'Update' END;

    BEGIN TRANSACTION;
        IF @ProblemId IS NOT NULL AND EXISTS (
            SELECT 1 FROM clinical.Problem WITH (UPDLOCK, HOLDLOCK) WHERE ProblemId = @ProblemId AND Status = 'EnteredInError')
            THROW 50005, 'An entry marked in error cannot be changed.', 1;

        IF @ProblemId IS NULL
        BEGIN
            INSERT clinical.Problem (PatientId, DiagnosisCode, Comment, OnsetDate, ResolvedDate, Status, ModifiedByStaffUserId, ChangeReason)
            VALUES (@PatientId, @DiagnosisCode, @Comment, @OnsetDate, @ResolvedDate, @Status, @ActingUserId, @ChangeReason);
            SET @SavedProblemId = SCOPE_IDENTITY();
        END
        ELSE
        BEGIN
            UPDATE clinical.Problem
            SET DiagnosisCode = @DiagnosisCode, Comment = @Comment, OnsetDate = @OnsetDate, ResolvedDate = @ResolvedDate,
                Status = @Status, ModifiedByStaffUserId = @ActingUserId, ChangeReason = @ChangeReason
            WHERE ProblemId = @ProblemId AND RowVer = @RowVer;
            IF @@ROWCOUNT = 0
                THROW 50004, 'The record changed since you opened it. Reload and try again.', 1;
            SET @SavedProblemId = @ProblemId;
        END;
        -- Written after the change so a new entry's ID is recorded; both commit together or not at all.
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = @Event, @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'Problem', @ObjectId = @SavedProblemId;
    COMMIT TRANSACTION;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_DiagnosisCode_Search
    @ActingUserId int,
    @Text         nvarchar(50),
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider',
         @Operation = 'DiagnosisCode_Search', @ClientIp = @ClientIp;

    SET @Text = LTRIM(RTRIM(ISNULL(@Text, N'')));
    DECLARE @Escaped nvarchar(200) = REPLACE(REPLACE(REPLACE(@Text, N'[', N'[[]'), N'%', N'[%]'), N'_', N'[_]');

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Search', @ClientIp = @ClientIp,
             @ObjectType = 'DiagnosisCode';
        SELECT TOP (25) Code, Description, Category
        INTO #result
        FROM ref.DiagnosisCode
        WHERE IsActive = 1 AND (Code LIKE @Escaped + N'%' OR Description LIKE N'%' + @Escaped + N'%')
        ORDER BY Code;
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY Code;
END;
GO
-- US-16. One screen. Result sets: patient, active problems, current medications, allergies,
-- list review stamps, latest vitals, last signed note, its addenda, its diagnoses.
CREATE OR ALTER PROCEDURE api.usp_Patient_GetSummary
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse',
         @Operation = 'Patient_GetSummary', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    DECLARE @LastEncounterId int;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'PatientSummary';

        SET @LastEncounterId = (SELECT TOP (1) EncounterId FROM clinical.Encounter
                                WHERE PatientId = @PatientId AND Status = 'Signed' ORDER BY CheckInAt DESC, EncounterId DESC);

        SELECT PatientId, MRN, FirstName, MiddleName, LastName, DateOfBirth, SexAtBirth
        INTO #patient FROM clinical.Patient WHERE PatientId = @PatientId;
        SELECT ProblemId, DiagnosisCode, Description, Comment, OnsetDate
        INTO #problems FROM clinical.vw_ActiveProblem WHERE PatientId = @PatientId;
        SELECT MedicationId, DrugName, DoseAmount, DoseUnit, Route, Frequency, StartDate, ChangeReason, LastChangedAtUtc, LastChangedBy
        INTO #medications FROM clinical.vw_ActiveMedication WHERE PatientId = @PatientId;
        SELECT AllergyId, Allergen, AllergenType, Reaction, Severity
        INTO #allergies FROM clinical.vw_ActiveAllergy WHERE PatientId = @PatientId;

        -- ChangedSinceReview: an allergy was added, edited, made inactive or marked in error at or after the
        -- latest review, so that review no longer confirms the current list (an empty list then is not
        -- "No known allergies"). ReviewedAtUtc keeps whole seconds, so changes within a second count as after.
        SELECT x.ListType, x.ReviewedAtUtc, u.first_name + N' ' + u.last_name AS ReviewedBy,
               CAST(CASE WHEN x.ListType = 'Allergy' AND EXISTS (
                        SELECT 1 FROM clinical.Allergy AS a
                        WHERE a.PatientId = @PatientId AND a.ValidFrom > DATEADD(second, -1, x.ReviewedAtUtc))
                    THEN 1 ELSE 0 END AS bit) AS ChangedSinceReview
        INTO #reviews
        FROM (SELECT ListType, ReviewedAtUtc, ReviewedByStaffUserId,
                     ROW_NUMBER() OVER (PARTITION BY ListType ORDER BY ReviewedAtUtc DESC, ReviewId DESC) AS n
              FROM clinical.ListReview WHERE PatientId = @PatientId) AS x
        JOIN web.StaffUser AS u ON u.id = x.ReviewedByStaffUserId
        WHERE x.n = 1;

        SELECT TOP (1) VitalsId, TakenAt, SystolicMmHg, DiastolicMmHg, PulseBpm, TempF, WeightLb, HeightIn, SpO2Pct,
               RespRatePerMin, PainScore
        INTO #vitals FROM clinical.vw_ValidVitals WHERE PatientId = @PatientId ORDER BY TakenAt DESC, VitalsId DESC;

        SELECT e.EncounterId, e.CheckInAt, e.SignedAt, u.first_name + N' ' + u.last_name AS SignedBy,
               n.NoteText, n.Assessment, n.PlanText
        INTO #note
        FROM clinical.Encounter AS e
        JOIN web.StaffUser AS u ON u.id = e.SignedByStaffUserId
        LEFT JOIN clinical.EncounterNote AS n ON n.EncounterId = e.EncounterId
        WHERE e.EncounterId = @LastEncounterId;

        SELECT a.AddendumId, a.AddendumText, a.CreatedAtUtc, u.first_name + N' ' + u.last_name AS CreatedBy
        INTO #addenda
        FROM clinical.EncounterAddendum AS a
        JOIN web.StaffUser AS u ON u.id = a.CreatedByStaffUserId
        WHERE a.EncounterId = @LastEncounterId;

        SELECT DiagnosisCode, Description, [Sequence]
        INTO #diagnoses FROM clinical.vw_ActiveEncounterDiagnosis WHERE EncounterId = @LastEncounterId;
    COMMIT TRANSACTION;

    SELECT * FROM #patient;
    SELECT * FROM #problems    ORDER BY OnsetDate;
    SELECT * FROM #medications ORDER BY DrugName;
    SELECT * FROM #allergies   ORDER BY Allergen;
    SELECT * FROM #reviews     ORDER BY ListType;
    SELECT * FROM #vitals;
    SELECT * FROM #note;
    SELECT * FROM #addenda     ORDER BY CreatedAtUtc, AddendumId;
    SELECT * FROM #diagnoses   ORDER BY [Sequence];
END;
GO
-- The Medical Assistant's view. The note itself is not included, only the last plan.
-- Result sets: patient, medications, allergies, problems, latest vitals, last plan.
CREATE OR ALTER PROCEDURE api.usp_Patient_GetRoomingView
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'MedicalAssistant',
         @Operation = 'Patient_GetRoomingView', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'RoomingView';

        SELECT PatientId, MRN, FirstName, MiddleName, LastName, DateOfBirth, SexAtBirth
        INTO #patient FROM clinical.Patient WHERE PatientId = @PatientId;
        SELECT MedicationId, DrugName, DoseAmount, DoseUnit, Route, Frequency
        INTO #medications FROM clinical.vw_ActiveMedication WHERE PatientId = @PatientId;
        SELECT AllergyId, Allergen, AllergenType, Reaction, Severity
        INTO #allergies FROM clinical.vw_ActiveAllergy WHERE PatientId = @PatientId;
        SELECT ProblemId, DiagnosisCode, Description, OnsetDate
        INTO #problems FROM clinical.vw_ActiveProblem WHERE PatientId = @PatientId;
        SELECT TOP (1) VitalsId, TakenAt, SystolicMmHg, DiastolicMmHg, PulseBpm, TempF, WeightLb, HeightIn, SpO2Pct,
               RespRatePerMin, PainScore
        INTO #vitals FROM clinical.vw_ValidVitals WHERE PatientId = @PatientId ORDER BY TakenAt DESC, VitalsId DESC;
        SELECT TOP (1) e.EncounterId, e.CheckInAt, n.PlanText
        INTO #plan
        FROM clinical.Encounter AS e
        JOIN clinical.EncounterNote AS n ON n.EncounterId = e.EncounterId
        WHERE e.PatientId = @PatientId AND e.Status = 'Signed'
        ORDER BY e.CheckInAt DESC, e.EncounterId DESC;
    COMMIT TRANSACTION;

    SELECT * FROM #patient;
    SELECT * FROM #medications ORDER BY DrugName;
    SELECT * FROM #allergies   ORDER BY Allergen;
    SELECT * FROM #problems    ORDER BY OnsetDate;
    SELECT * FROM #vitals;
    SELECT * FROM #plan;
END;
GO
