-- Run as deploy, after 30_api_security. The nine role-based reports (US-22 to US-26).
-- Same pattern as the api procedures: check the caller, write the audit row, read into temp tables,
-- commit, return. Audit Detail holds non-identifying filters only.
-- Date filters are practice-local dates; stored times are UTC.
SET NOCOUNT ON;
GO
-- RPT-1: patients with a chronic problem and no recent visit. One row per patient and problem.
CREATE OR ALTER PROCEDURE rpt.usp_FollowUpDue
    @ActingUserId        int,
    @Months              int         = NULL,   -- default: practice setting FollowUpMonths
    @DiagnosisCode       varchar(8)  = NULL,
    @ProviderStaffUserId int         = NULL,   -- provider of the last visit
    @ClientIp            varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse',
         @Operation = 'RPT-1', @ClientIp = @ClientIp;

    SET @Months = ISNULL(@Months,
        ISNULL((SELECT TRY_CONVERT(int, SettingValue) FROM app.PracticeSetting WHERE SettingKey = 'FollowUpMonths'), 6));
    IF @Months NOT BETWEEN 1 AND 60
        THROW 50006, 'Months must be from 1 to 60.', 1;
    IF @DiagnosisCode IS NOT NULL AND NOT EXISTS (SELECT 1 FROM ref.DiagnosisCode WHERE Code = @DiagnosisCode)
        THROW 50006, 'Choose a diagnosis code from the list.', 1;

    DECLARE @Cutoff datetime2(0) = DATEADD(month, -@Months, SYSUTCDATETIME());
    DECLARE @Detail nvarchar(400) = CONCAT(N'months=', @Months, N'; code=', ISNULL(@DiagnosisCode, 'any'),
        N'; provider=', ISNULL(CONVERT(nvarchar(12), @ProviderStaffUserId), N'any'));

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'ReportRun', @ClientIp = @ClientIp,
             @ObjectType = 'RPT-1', @Detail = @Detail;

        WITH LastVisit AS (
            SELECT PatientId, CheckInAt, ProviderStaffUserId,
                   ROW_NUMBER() OVER (PARTITION BY PatientId ORDER BY CheckInAt DESC, EncounterId DESC) AS n
            FROM clinical.Encounter
            WHERE Status <> 'Cancelled')
        SELECT p.PatientId, p.FirstName, p.LastName, p.DateOfBirth, x.DiagnosisCode, x.Description AS Problem,
               v.CheckInAt AS LastVisitAtUtc, u.first_name + N' ' + u.last_name AS LastProvider
        INTO #result
        FROM clinical.vw_ActiveProblem AS x
        JOIN clinical.Patient AS p ON p.PatientId = x.PatientId AND p.IsActive = 1
        LEFT JOIN LastVisit AS v ON v.PatientId = p.PatientId AND v.n = 1
        LEFT JOIN web.StaffUser AS u ON u.id = v.ProviderStaffUserId
        WHERE x.IsChronic = 1
          AND (v.CheckInAt IS NULL OR v.CheckInAt < @Cutoff)
          AND (@DiagnosisCode IS NULL OR x.DiagnosisCode = @DiagnosisCode)
          AND (@ProviderStaffUserId IS NULL OR v.ProviderStaffUserId = @ProviderStaffUserId)
        OPTION (RECOMPILE);
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY LastVisitAtUtc, LastName, FirstName;
END;
GO
-- RPT-2: patients with active hypertension whose latest blood pressure is above the goal.
CREATE OR ALTER PROCEDURE rpt.usp_BloodPressureAboveGoal
    @ActingUserId        int,
    @GoalSystolic        smallint    = NULL,   -- default: practice setting
    @GoalDiastolic       smallint    = NULL,
    @ProviderStaffUserId int         = NULL,   -- provider of the visit where it was taken
    @ClientIp            varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,Nurse',
         @Operation = 'RPT-2', @ClientIp = @ClientIp;

    SET @GoalSystolic = ISNULL(@GoalSystolic,
        ISNULL((SELECT TRY_CONVERT(smallint, SettingValue) FROM app.PracticeSetting WHERE SettingKey = 'BpGoalSystolic'), 140));
    SET @GoalDiastolic = ISNULL(@GoalDiastolic,
        ISNULL((SELECT TRY_CONVERT(smallint, SettingValue) FROM app.PracticeSetting WHERE SettingKey = 'BpGoalDiastolic'), 90));
    IF @GoalSystolic NOT BETWEEN 90 AND 200 OR @GoalDiastolic NOT BETWEEN 50 AND 130
        THROW 50006, 'The blood pressure goal is out of range.', 1;

    DECLARE @Detail nvarchar(400) = CONCAT(N'goal=', @GoalSystolic, N'/', @GoalDiastolic,
        N'; provider=', ISNULL(CONVERT(nvarchar(12), @ProviderStaffUserId), N'any'));

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'ReportRun', @ClientIp = @ClientIp,
             @ObjectType = 'RPT-2', @Detail = @Detail;

        WITH Latest AS (
            SELECT PatientId, EncounterId, TakenAt, SystolicMmHg, DiastolicMmHg,
                   ROW_NUMBER() OVER (PARTITION BY PatientId ORDER BY TakenAt DESC, VitalsId DESC) AS n
            FROM clinical.vw_ValidVitals
            WHERE SystolicMmHg IS NOT NULL)
        SELECT p.PatientId, p.FirstName, p.LastName, p.DateOfBirth, v.SystolicMmHg, v.DiastolicMmHg,
               v.TakenAt AS TakenAtUtc, u.first_name + N' ' + u.last_name AS Provider
        INTO #result
        FROM Latest AS v
        JOIN clinical.Patient AS p ON p.PatientId = v.PatientId AND p.IsActive = 1
        JOIN clinical.Encounter AS e ON e.EncounterId = v.EncounterId
        JOIN web.StaffUser AS u ON u.id = e.ProviderStaffUserId
        WHERE v.n = 1
          AND (v.SystolicMmHg > @GoalSystolic OR v.DiastolicMmHg > @GoalDiastolic)
          AND EXISTS (SELECT 1 FROM clinical.vw_ActiveProblem AS x
                      WHERE x.PatientId = p.PatientId AND x.Category = 'Hypertension')
          AND (@ProviderStaffUserId IS NULL OR e.ProviderStaffUserId = @ProviderStaffUserId)
        OPTION (RECOMPILE);
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY SystolicMmHg DESC, DiastolicMmHg DESC, LastName;
END;
GO
-- RPT-3: encounters with insurance and codes, for entering claims in the billing software.
-- No notes or vitals. Coverage is the plan in effect on the date of the visit.
-- @ForExport = 1 is the CSV download: the same rows, audited as Export instead of ReportRun.
CREATE OR ALTER PROCEDURE rpt.usp_BillingEncounters
    @ActingUserId        int,
    @FromDate            date        = NULL,   -- default: today at the practice
    @ToDate              date        = NULL,
    @ProviderStaffUserId int         = NULL,
    @ClientIp            varchar(45) = NULL,
    @ForExport           bit         = 0
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Billing',
         @Operation = 'RPT-3', @ClientIp = @ClientIp;

    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    SET @ToDate = ISNULL(@ToDate, CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE @Zone));
    SET @FromDate = ISNULL(@FromDate, @ToDate);
    IF @FromDate > @ToDate OR DATEDIFF(day, @FromDate, @ToDate) > 92
        THROW 50006, 'Choose a date range of up to three months.', 1;
    DECLARE @FromUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), @FromDate) AT TIME ZONE @Zone AT TIME ZONE 'UTC');
    DECLARE @ToUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), DATEADD(day, 1, @ToDate)) AT TIME ZONE @Zone AT TIME ZONE 'UTC');

    DECLARE @Detail nvarchar(400) = CONCAT(N'from=', @FromDate, N'; to=', @ToDate,
        N'; provider=', ISNULL(CONVERT(nvarchar(12), @ProviderStaffUserId), N'any'),
        CASE WHEN @ForExport = 1 THEN N'; format=csv' ELSE N'' END);
    DECLARE @EventType varchar(24) = CASE WHEN @ForExport = 1 THEN 'Export' ELSE 'ReportRun' END;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = @EventType, @ClientIp = @ClientIp,
             @ObjectType = 'RPT-3', @Detail = @Detail;

        SELECT e.EncounterId, CONVERT(date, e.CheckInAt AT TIME ZONE 'UTC' AT TIME ZONE @Zone) AS VisitDate,
               p.PatientId, p.FirstName, p.LastName, p.DateOfBirth,
               c1.PayerName AS PrimaryPayer, c1.MemberId AS PrimaryMemberId, c1.GroupNumber AS PrimaryGroup,
               c2.PayerName AS SecondaryPayer, c2.MemberId AS SecondaryMemberId,
               u.first_name + N' ' + u.last_name AS Provider,
               (SELECT STRING_AGG(d.DiagnosisCode, ', ') WITHIN GROUP (ORDER BY d.[Sequence])
                FROM clinical.vw_ActiveEncounterDiagnosis AS d WHERE d.EncounterId = e.EncounterId) AS DiagnosisCodes,
               CONVERT(bit, CASE WHEN e.Status = 'Signed' THEN 1 ELSE 0 END) AS IsSigned
        INTO #result
        FROM clinical.Encounter AS e
        JOIN clinical.Patient AS p ON p.PatientId = e.PatientId
        JOIN web.StaffUser AS u ON u.id = e.ProviderStaffUserId
        OUTER APPLY (SELECT TOP (1) y.PayerName, i.MemberId, i.GroupNumber
                     FROM clinical.PatientInsurance AS i JOIN ref.Payer AS y ON y.PayerId = i.PayerId
                     WHERE i.PatientId = e.PatientId AND i.CoverageRank = 1
                       AND i.EffectiveDate <= CONVERT(date, e.CheckInAt AT TIME ZONE 'UTC' AT TIME ZONE @Zone)
                       AND (i.EndDate >= CONVERT(date, e.CheckInAt AT TIME ZONE 'UTC' AT TIME ZONE @Zone)
                            OR (i.EndDate IS NULL AND i.IsActive = 1))
                     ORDER BY i.EffectiveDate DESC, i.InsuranceId DESC) AS c1
        OUTER APPLY (SELECT TOP (1) y.PayerName, i.MemberId
                     FROM clinical.PatientInsurance AS i JOIN ref.Payer AS y ON y.PayerId = i.PayerId
                     WHERE i.PatientId = e.PatientId AND i.CoverageRank = 2
                       AND i.EffectiveDate <= CONVERT(date, e.CheckInAt AT TIME ZONE 'UTC' AT TIME ZONE @Zone)
                       AND (i.EndDate >= CONVERT(date, e.CheckInAt AT TIME ZONE 'UTC' AT TIME ZONE @Zone)
                            OR (i.EndDate IS NULL AND i.IsActive = 1))
                     ORDER BY i.EffectiveDate DESC, i.InsuranceId DESC) AS c2
        WHERE e.CheckInAt >= @FromUtc AND e.CheckInAt < @ToUtc AND e.Status <> 'Cancelled'
          AND (@ProviderStaffUserId IS NULL OR e.ProviderStaffUserId = @ProviderStaffUserId)
        OPTION (RECOMPILE);
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY VisitDate, LastName, FirstName;
END;
GO
-- RPT-4: signed encounters with no active diagnosis code.
CREATE OR ALTER PROCEDURE rpt.usp_EncountersMissingCodes
    @ActingUserId        int,
    @FromDate            date        = NULL,   -- default: the last 30 days
    @ToDate              date        = NULL,
    @ProviderStaffUserId int         = NULL,
    @ClientIp            varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Billing,Provider',
         @Operation = 'RPT-4', @ClientIp = @ClientIp;

    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    SET @ToDate = ISNULL(@ToDate, CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE @Zone));
    SET @FromDate = ISNULL(@FromDate, DATEADD(day, -30, @ToDate));
    IF @FromDate > @ToDate OR DATEDIFF(day, @FromDate, @ToDate) > 1100
        THROW 50006, 'Choose a date range of up to three years.', 1;
    DECLARE @FromUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), @FromDate) AT TIME ZONE @Zone AT TIME ZONE 'UTC');
    DECLARE @ToUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), DATEADD(day, 1, @ToDate)) AT TIME ZONE @Zone AT TIME ZONE 'UTC');

    DECLARE @Detail nvarchar(400) = CONCAT(N'from=', @FromDate, N'; to=', @ToDate,
        N'; provider=', ISNULL(CONVERT(nvarchar(12), @ProviderStaffUserId), N'any'));

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'ReportRun', @ClientIp = @ClientIp,
             @ObjectType = 'RPT-4', @Detail = @Detail;

        SELECT e.EncounterId, CONVERT(date, e.CheckInAt AT TIME ZONE 'UTC' AT TIME ZONE @Zone) AS VisitDate,
               p.PatientId, p.FirstName, p.LastName, u.first_name + N' ' + u.last_name AS Provider
        INTO #result
        FROM clinical.Encounter AS e
        JOIN clinical.Patient AS p ON p.PatientId = e.PatientId
        JOIN web.StaffUser AS u ON u.id = e.ProviderStaffUserId
        WHERE e.Status = 'Signed' AND e.CheckInAt >= @FromUtc AND e.CheckInAt < @ToUtc
          AND NOT EXISTS (SELECT 1 FROM clinical.vw_ActiveEncounterDiagnosis AS d WHERE d.EncounterId = e.EncounterId)
          AND (@ProviderStaffUserId IS NULL OR e.ProviderStaffUserId = @ProviderStaffUserId)
        OPTION (RECOMPILE);
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY VisitDate, LastName, FirstName;
END;
GO
-- RPT-5: visits per provider per month. A visit is "new" when the patient had no earlier one.
-- Returns no patient identifiers.
CREATE OR ALTER PROCEDURE rpt.usp_VisitVolume
    @ActingUserId        int,
    @FromMonth           date        = NULL,   -- any day in the month; default: the last 12 months
    @ToMonth             date        = NULL,
    @ProviderStaffUserId int         = NULL,
    @ClientIp            varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'PracticeManager',
         @Operation = 'RPT-5', @ClientIp = @ClientIp;

    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    DECLARE @Today date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE @Zone);
    SET @ToMonth = ISNULL(@ToMonth, @Today);
    SET @ToMonth = DATEFROMPARTS(YEAR(@ToMonth), MONTH(@ToMonth), 1);
    SET @FromMonth = ISNULL(@FromMonth, DATEADD(month, -11, @ToMonth));
    SET @FromMonth = DATEFROMPARTS(YEAR(@FromMonth), MONTH(@FromMonth), 1);
    IF @FromMonth > @ToMonth OR DATEDIFF(month, @FromMonth, @ToMonth) > 35
        THROW 50006, 'Choose a range of up to 36 months.', 1;

    DECLARE @Detail nvarchar(400) = CONCAT(N'from=', @FromMonth, N'; to=', @ToMonth,
        N'; provider=', ISNULL(CONVERT(nvarchar(12), @ProviderStaffUserId), N'any'));

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'ReportRun', @ClientIp = @ClientIp,
             @ObjectType = 'RPT-5', @Detail = @Detail;

        -- Visit numbers are counted over all history before the month filter is applied.
        WITH Visits AS (
            SELECT ProviderStaffUserId,
                   CONVERT(date, CheckInAt AT TIME ZONE 'UTC' AT TIME ZONE @Zone) AS VisitDate,
                   ROW_NUMBER() OVER (PARTITION BY PatientId ORDER BY CheckInAt, EncounterId) AS VisitNumber
            FROM clinical.Encounter
            WHERE Status <> 'Cancelled')
        SELECT DATEFROMPARTS(YEAR(v.VisitDate), MONTH(v.VisitDate), 1) AS VisitMonth,
               v.ProviderStaffUserId, u.first_name + N' ' + u.last_name AS Provider,
               COUNT(*) AS Visits,
               SUM(CASE WHEN v.VisitNumber = 1 THEN 1 ELSE 0 END) AS NewPatientVisits,
               SUM(CASE WHEN v.VisitNumber > 1 THEN 1 ELSE 0 END) AS EstablishedPatientVisits
        INTO #result
        FROM Visits AS v
        JOIN web.StaffUser AS u ON u.id = v.ProviderStaffUserId
        WHERE v.VisitDate >= @FromMonth AND v.VisitDate < DATEADD(month, 1, @ToMonth)
          AND (@ProviderStaffUserId IS NULL OR v.ProviderStaffUserId = @ProviderStaffUserId)
        GROUP BY DATEFROMPARTS(YEAR(v.VisitDate), MONTH(v.VisitDate), 1), v.ProviderStaffUserId, u.first_name, u.last_name
        OPTION (RECOMPILE);
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY VisitMonth, Provider;
END;
GO
-- RPT-6: who looked at or changed one patient's record.
CREATE OR ALTER PROCEDURE rpt.usp_AccessByPatient
    @ActingUserId int,
    @PatientId    int,
    @FromDate     date        = NULL,   -- default: the last 30 days
    @ToDate       date        = NULL,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'PracticeManager',
         @Operation = 'RPT-6', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;
    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    SET @ToDate = ISNULL(@ToDate, CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE @Zone));
    SET @FromDate = ISNULL(@FromDate, DATEADD(day, -30, @ToDate));
    IF @FromDate > @ToDate OR DATEDIFF(day, @FromDate, @ToDate) > 2200
        THROW 50006, 'Choose a date range of up to six years.', 1;
    DECLARE @FromUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), @FromDate) AT TIME ZONE @Zone AT TIME ZONE 'UTC');
    DECLARE @ToUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), DATEADD(day, 1, @ToDate)) AT TIME ZONE @Zone AT TIME ZONE 'UTC');
    DECLARE @Detail nvarchar(400) = CONCAT(N'from=', @FromDate, N'; to=', @ToDate);

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'ReportRun', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'RPT-6', @Detail = @Detail;

        SELECT a.AuditEventId,
               CONVERT(datetime2(0), a.OccurredAtUtc AT TIME ZONE 'UTC' AT TIME ZONE @Zone) AS OccurredAtLocal,
               a.Username, a.RoleCode, a.EventType AS Action, a.ObjectType, a.Outcome, b.Reason AS BreakGlassReason
        INTO #result
        FROM audit.AuditEvent AS a
        LEFT JOIN audit.BreakGlassAccess AS b
               ON b.BreakGlassId = a.ObjectId AND a.ObjectType IN ('BreakGlassAccess', 'BreakGlassChart')
              AND b.PatientId = a.PatientId
        WHERE a.PatientId = @PatientId AND a.OccurredAtUtc >= @FromUtc AND a.OccurredAtUtc < @ToUtc
        OPTION (RECOMPILE);
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY AuditEventId DESC;
END;
GO
-- RPT-7: what one user accessed. Result sets: per patient, then totals per action.
-- "After hours" means outside the practice's office hours, or on a weekend.
CREATE OR ALTER PROCEDURE rpt.usp_AccessByUser
    @ActingUserId int,
    @StaffUserId  int,
    @FromDate     date        = NULL,   -- default: the last 30 days
    @ToDate       date        = NULL,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'PracticeManager',
         @Operation = 'RPT-7', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM web.StaffUser WHERE id = @StaffUserId)
        THROW 50003, 'User not found.', 1;
    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    DECLARE @Open time(0) = ISNULL(
        (SELECT TRY_CONVERT(time(0), SettingValue) FROM app.PracticeSetting WHERE SettingKey = 'OfficeOpen'), '08:00');
    DECLARE @Close time(0) = ISNULL(
        (SELECT TRY_CONVERT(time(0), SettingValue) FROM app.PracticeSetting WHERE SettingKey = 'OfficeClose'), '17:00');
    SET @ToDate = ISNULL(@ToDate, CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE @Zone));
    SET @FromDate = ISNULL(@FromDate, DATEADD(day, -30, @ToDate));
    IF @FromDate > @ToDate OR DATEDIFF(day, @FromDate, @ToDate) > 2200
        THROW 50006, 'Choose a date range of up to six years.', 1;
    DECLARE @FromUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), @FromDate) AT TIME ZONE @Zone AT TIME ZONE 'UTC');
    DECLARE @ToUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), DATEADD(day, 1, @ToDate)) AT TIME ZONE @Zone AT TIME ZONE 'UTC');
    DECLARE @Detail nvarchar(400) = CONCAT(N'from=', @FromDate, N'; to=', @ToDate);

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'ReportRun', @ClientIp = @ClientIp,
             @ObjectType = 'RPT-7', @ObjectId = @StaffUserId, @Detail = @Detail;

        SELECT a.PatientId, a.EventType, a.Outcome, l.LocalAt,
               -- 1900-01-01 was a Monday, so days 5 and 6 of each week from it are the weekend.
               CASE WHEN DATEDIFF(day, '19000101', CONVERT(date, l.LocalAt)) % 7 >= 5
                      OR CONVERT(time(0), l.LocalAt) < @Open OR CONVERT(time(0), l.LocalAt) >= @Close
                    THEN 1 ELSE 0 END AS AfterHours
        INTO #events
        FROM audit.AuditEvent AS a
        CROSS APPLY (SELECT CONVERT(datetime2(0), a.OccurredAtUtc AT TIME ZONE 'UTC' AT TIME ZONE @Zone) AS LocalAt) AS l
        WHERE a.StaffUserId = @StaffUserId AND a.OccurredAtUtc >= @FromUtc AND a.OccurredAtUtc < @ToUtc
        OPTION (RECOMPILE);

        SELECT e.PatientId, p.FirstName, p.LastName, p.DateOfBirth,
               COUNT(*) AS Actions,
               SUM(CASE WHEN e.EventType = 'View' THEN 1 ELSE 0 END) AS Views,
               SUM(CASE WHEN e.EventType IN ('Create', 'Update') THEN 1 ELSE 0 END) AS Changes,
               SUM(CASE WHEN e.Outcome = 'Denied' THEN 1 ELSE 0 END) AS Denied,
               SUM(CASE WHEN e.EventType = 'BreakGlass' THEN 1 ELSE 0 END) AS BreakGlassUses,
               SUM(e.AfterHours) AS AfterHoursActions,
               MIN(e.LocalAt) AS FirstAtLocal, MAX(e.LocalAt) AS LastAtLocal
        INTO #patients
        FROM #events AS e
        JOIN clinical.Patient AS p ON p.PatientId = e.PatientId
        GROUP BY e.PatientId, p.FirstName, p.LastName, p.DateOfBirth;

        SELECT EventType, Outcome, COUNT(*) AS Actions, SUM(AfterHours) AS AfterHoursActions
        INTO #totals FROM #events GROUP BY EventType, Outcome;
    COMMIT TRANSACTION;

    SELECT * FROM #patients ORDER BY BreakGlassUses DESC, AfterHoursActions DESC, Actions DESC;
    SELECT * FROM #totals ORDER BY EventType, Outcome;
END;
GO
-- RPT-8: sign-in, account, denial and break-glass events.
-- The System Admin sees no patient identifiers, reasons, or IDs that point at patient records.
CREATE OR ALTER PROCEDURE rpt.usp_SecurityEvents
    @ActingUserId int,
    @FromDate     date        = NULL,   -- default: the last 30 days
    @ToDate       date        = NULL,
    @EventType    varchar(24) = NULL,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'PracticeManager,SystemAdmin',
         @Operation = 'RPT-8', @ClientIp = @ClientIp;

    IF @EventType IS NOT NULL AND @EventType NOT IN ('SignInFailed', 'Lockout', 'MfaEnrolled', 'AccountCreated',
            'AccountDisabled', 'AccountChanged', 'PasswordReset', 'BreakGlass', 'AccessDenied')
        THROW 50006, 'That is not a security event type.', 1;
    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    SET @ToDate = ISNULL(@ToDate, CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE @Zone));
    SET @FromDate = ISNULL(@FromDate, DATEADD(day, -30, @ToDate));
    IF @FromDate > @ToDate OR DATEDIFF(day, @FromDate, @ToDate) > 2200
        THROW 50006, 'Choose a date range of up to six years.', 1;
    DECLARE @FromUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), @FromDate) AT TIME ZONE @Zone AT TIME ZONE 'UTC');
    DECLARE @ToUtc datetime2(0) = CONVERT(datetime2(0), CONVERT(datetime2(0), DATEADD(day, 1, @ToDate)) AT TIME ZONE @Zone AT TIME ZONE 'UTC');
    DECLARE @Manager bit = CASE WHEN EXISTS (SELECT 1 FROM web.StaffUser WHERE id = @ActingUserId AND RoleCode = 'PracticeManager')
                                THEN 1 ELSE 0 END;
    DECLARE @Detail nvarchar(400) = CONCAT(N'from=', @FromDate, N'; to=', @ToDate, N'; type=', ISNULL(@EventType, 'any'));

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'ReportRun', @ClientIp = @ClientIp,
             @ObjectType = 'RPT-8', @Detail = @Detail;

        SELECT a.AuditEventId,
               CONVERT(datetime2(0), a.OccurredAtUtc AT TIME ZONE 'UTC' AT TIME ZONE @Zone) AS OccurredAtLocal,
               a.EventType, a.Outcome, a.Username, a.RoleCode, a.ClientIp, a.ObjectType,
               CASE WHEN @Manager = 1 OR a.ObjectType = 'StaffUser' THEN a.ObjectId END AS ObjectId,
               CASE WHEN @Manager = 1 THEN a.PatientId END AS PatientId,
               CASE WHEN @Manager = 1 THEN p.FirstName + N' ' + p.LastName END AS PatientName,
               CASE WHEN @Manager = 1 THEN b.Reason END AS BreakGlassReason
        INTO #result
        FROM audit.AuditEvent AS a
        LEFT JOIN clinical.Patient AS p ON p.PatientId = a.PatientId
        LEFT JOIN audit.BreakGlassAccess AS b ON a.EventType = 'BreakGlass' AND b.BreakGlassId = a.ObjectId
        WHERE a.OccurredAtUtc >= @FromUtc AND a.OccurredAtUtc < @ToUtc
          AND a.EventType IN ('SignInFailed', 'Lockout', 'MfaEnrolled', 'AccountCreated', 'AccountDisabled',
                              'AccountChanged', 'PasswordReset', 'BreakGlass', 'AccessDenied')
          AND (@EventType IS NULL OR a.EventType = @EventType)
        OPTION (RECOMPILE);
    COMMIT TRANSACTION;

    SELECT * FROM #result ORDER BY AuditEventId DESC;
END;
GO
-- RPT-9: one patient's full record, to answer an access request (US-26, 45 CFR 164.524).
-- Entries marked in error are included with their status. Insurance is not part of the export.
-- Result sets: demographics, problems, medications, medication history, allergies, encounters with
-- notes, addenda, diagnoses, vitals, amendments.
CREATE OR ALTER PROCEDURE rpt.usp_PatientExport
    @ActingUserId int,
    @PatientId    int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'Provider,PracticeManager',
         @Operation = 'RPT-9', @ClientIp = @ClientIp;

    IF NOT EXISTS (SELECT 1 FROM clinical.Patient WHERE PatientId = @PatientId)
        THROW 50003, 'Patient not found.', 1;

    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Export', @ClientIp = @ClientIp,
             @PatientId = @PatientId, @ObjectType = 'RPT-9', @ObjectId = @PatientId;

        SELECT PatientId, MRN, FirstName, MiddleName, LastName, DateOfBirth, SexAtBirth, AddressLine1, AddressLine2,
               City, StateCode, PostalCode, Phone, IsActive, InactiveReason
        INTO #patient FROM clinical.Patient WHERE PatientId = @PatientId;
        SELECT p.DiagnosisCode, d.Description, p.Comment, p.OnsetDate, p.ResolvedDate, p.Status, p.ChangeReason
        INTO #problems
        FROM clinical.Problem AS p JOIN ref.DiagnosisCode AS d ON d.Code = p.DiagnosisCode
        WHERE p.PatientId = @PatientId;
        SELECT MedicationId, DrugName, DoseAmount, DoseUnit, Route, Frequency, StartDate, EndDate, Status, OutsidePrescriber
        INTO #medications FROM clinical.Medication WHERE PatientId = @PatientId;
        SELECT m.MedicationId, m.DrugName, m.DoseAmount, m.DoseUnit, m.Frequency, m.Status, m.ChangeReason,
               u.first_name + N' ' + u.last_name AS ChangedBy, m.ValidFrom AS ChangedAtUtc
        INTO #history
        FROM clinical.Medication FOR SYSTEM_TIME ALL AS m
        JOIN web.StaffUser AS u ON u.id = m.ModifiedByStaffUserId
        WHERE m.PatientId = @PatientId;
        SELECT Allergen, AllergenType, Reaction, Severity, OnsetDate, Status, ChangeReason
        INTO #allergies FROM clinical.Allergy WHERE PatientId = @PatientId;
        SELECT e.EncounterId, e.CheckInAt AS CheckInAtUtc, e.Status, e.ChiefComplaint, e.IntakeNotes,
               u.first_name + N' ' + u.last_name AS Provider, e.SignedAt AS SignedAtUtc,
               n.NoteText, n.Assessment, n.PlanText
        INTO #encounters
        FROM clinical.Encounter AS e
        JOIN web.StaffUser AS u ON u.id = e.ProviderStaffUserId
        LEFT JOIN clinical.EncounterNote AS n ON n.EncounterId = e.EncounterId
        WHERE e.PatientId = @PatientId;
        SELECT a.EncounterId, a.AddendumText, a.CreatedAtUtc, u.first_name + N' ' + u.last_name AS CreatedBy
        INTO #addenda
        FROM clinical.EncounterAddendum AS a
        JOIN clinical.Encounter AS e ON e.EncounterId = a.EncounterId
        JOIN web.StaffUser AS u ON u.id = a.CreatedByStaffUserId
        WHERE e.PatientId = @PatientId;
        SELECT x.EncounterId, x.DiagnosisCode, d.Description, x.[Sequence], x.Status, x.ChangeReason
        INTO #diagnoses
        FROM clinical.EncounterDiagnosis AS x
        JOIN clinical.Encounter AS e ON e.EncounterId = x.EncounterId
        JOIN ref.DiagnosisCode AS d ON d.Code = x.DiagnosisCode
        WHERE e.PatientId = @PatientId;
        SELECT v.EncounterId, v.TakenAt AS TakenAtUtc, v.SystolicMmHg, v.DiastolicMmHg, v.PulseBpm, v.TempF,
               v.WeightLb, v.HeightIn, v.SpO2Pct, v.RespRatePerMin, v.PainScore, v.Position, v.VitalsNote,
               v.Status, v.ChangeReason
        INTO #vitals
        FROM clinical.Vitals AS v
        JOIN clinical.Encounter AS e ON e.EncounterId = v.EncounterId
        WHERE e.PatientId = @PatientId;
        SELECT EncounterId, RequestedOn, RequestedBy, TargetDescription, AmendmentText, Decision, DenialReason, RecordedAtUtc
        INTO #amendments FROM clinical.Amendment WHERE PatientId = @PatientId;
    COMMIT TRANSACTION;

    SELECT * FROM #patient;
    SELECT * FROM #problems    ORDER BY OnsetDate;
    SELECT * FROM #medications ORDER BY Status, DrugName;
    SELECT * FROM #history     ORDER BY MedicationId, ChangedAtUtc;
    SELECT * FROM #allergies   ORDER BY Allergen;
    SELECT * FROM #encounters  ORDER BY CheckInAtUtc;
    SELECT * FROM #addenda     ORDER BY CreatedAtUtc;
    SELECT * FROM #diagnoses   ORDER BY EncounterId, [Sequence];
    SELECT * FROM #vitals      ORDER BY TakenAtUtc;
    SELECT * FROM #amendments  ORDER BY RecordedAtUtc;
END;
GO
