-- Run as deploy. US-30 practice configuration and versioned changes.
SET NOCOUNT ON;
GO
CREATE OR ALTER VIEW app.vw_EditablePracticeSetting
AS
    SELECT SettingKey, SettingValue, ValidFrom, ModifiedByStaffUserId
    FROM app.PracticeSetting
    WHERE SettingKey IN ('PracticeName', 'TimeZone', 'OfficeOpen', 'OfficeClose',
                         'BpGoalSystolic', 'BpGoalDiastolic', 'FollowUpMonths');
GO
CREATE OR ALTER PROCEDURE api.usp_PracticeSetting_Get
    @ActingUserId int,
    @ClientIp     varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'PracticeManager',
         @Operation = 'PracticeSetting_Get', @ClientIp = @ClientIp;

    DECLARE @Version binary(32);
    BEGIN TRANSACTION;
        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'View', @ClientIp = @ClientIp,
             @ObjectType = 'PracticeSetting';

        SELECT SettingKey, SettingValue, ValidFrom, ModifiedByStaffUserId
        INTO #settings FROM app.vw_EditablePracticeSetting WITH (HOLDLOCK);
        IF @@ROWCOUNT <> 7
            THROW 50005, 'Practice settings are unavailable.', 1;
        SET @Version = HASHBYTES('SHA2_256', (SELECT * FROM #settings ORDER BY SettingKey FOR JSON PATH));

        SELECT name AS TimeZone INTO #zones FROM sys.time_zone_info;
        SELECT first_name AS FirstName, last_name AS LastName, Credentials INTO #providers
        FROM web.StaffUser WHERE RoleCode = 'Provider' AND is_active = 1;

        ;WITH versions AS (
            SELECT s.SettingKey, s.SettingValue, s.ValidFrom, s.ModifiedByStaffUserId,
                   LAG(s.SettingValue) OVER (PARTITION BY s.SettingKey ORDER BY s.ValidFrom, s.ValidTo) AS PreviousValue
            FROM app.PracticeSetting FOR SYSTEM_TIME ALL AS s
            JOIN #settings AS current_settings ON current_settings.SettingKey = s.SettingKey
        )
        SELECT TOP (20) v.SettingKey, v.PreviousValue, v.SettingValue, v.ValidFrom AS ChangedAt,
               u.username AS ChangedBy
        INTO #changes FROM versions AS v JOIN web.StaffUser AS u ON u.id = v.ModifiedByStaffUserId
        WHERE v.PreviousValue IS NOT NULL
        ORDER BY v.ValidFrom DESC, v.SettingKey;
    COMMIT TRANSACTION;

    SELECT @Version AS SettingsVersion;
    SELECT SettingKey, SettingValue FROM #settings ORDER BY SettingKey;
    SELECT TimeZone FROM #zones ORDER BY TimeZone;
    SELECT FirstName, LastName, Credentials FROM #providers ORDER BY LastName, FirstName;
    SELECT SettingKey, PreviousValue, SettingValue, ChangedAt, ChangedBy FROM #changes ORDER BY ChangedAt DESC, SettingKey;
END;
GO
CREATE OR ALTER PROCEDURE api.usp_PracticeSetting_Save
    @ActingUserId    int,
    @ExpectedVersion binary(32),
    @Settings        nvarchar(max),
    @ClientIp        varchar(45) = NULL
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    SET IMPLICIT_TRANSACTIONS OFF;
    EXEC app.usp_RequireActor @ActingUserId = @ActingUserId, @AllowedRoles = 'PracticeManager',
         @Operation = 'PracticeSetting_Save', @ClientIp = @ClientIp;

    IF ISNULL(ISJSON(@Settings, OBJECT), 0) = 0 OR DATALENGTH(@Settings) > 8000
        THROW 50006, 'Enter the seven practice settings.', 1;

    SELECT [key] AS SettingKey, value AS SettingValue, type AS JsonType
    INTO #submitted FROM OPENJSON(@Settings);

    IF (SELECT COUNT(*) FROM #submitted) <> 7
        OR (SELECT COUNT(DISTINCT SettingKey) FROM #submitted) <> 7
        OR EXISTS (
            SELECT 1 FROM #submitted WHERE JsonType <> 1
                OR DATALENGTH(SettingKey) <> DATALENGTH(RTRIM(SettingKey))
                OR SettingKey NOT IN (N'PracticeName', N'TimeZone', N'OfficeOpen', N'OfficeClose',
                                      N'BpGoalSystolic', N'BpGoalDiastolic', N'FollowUpMonths')
        )
        THROW 50006, 'Enter the seven practice settings.', 1;

    DECLARE @Name nvarchar(max) = (SELECT SettingValue FROM #submitted WHERE SettingKey = N'PracticeName'),
            @Zone nvarchar(max) = (SELECT SettingValue FROM #submitted WHERE SettingKey = N'TimeZone'),
            @Open nvarchar(max) = (SELECT SettingValue FROM #submitted WHERE SettingKey = N'OfficeOpen'),
            @Close nvarchar(max) = (SELECT SettingValue FROM #submitted WHERE SettingKey = N'OfficeClose');
    IF LEN(@Name) = 0 OR DATALENGTH(@Name) > 240 OR DATALENGTH(@Name) <> DATALENGTH(TRIM(@Name))
        OR EXISTS (
            SELECT 1 FROM GENERATE_SERIES(1, 120) AS n
            CROSS APPLY (VALUES (UNICODE(SUBSTRING(@Name, n.value, 1)))) AS c (CodePoint)
            WHERE c.CodePoint BETWEEN 0 AND 31 OR c.CodePoint BETWEEN 127 AND 159
        )
        THROW 50006, 'Enter a valid practice name.', 1;
    IF NOT EXISTS (
        SELECT 1 FROM sys.time_zone_info
        WHERE name COLLATE Latin1_General_100_BIN2 = @Zone AND DATALENGTH(name) = DATALENGTH(@Zone)
    )
        THROW 50006, 'Choose a supported time zone.', 1;

    IF DATALENGTH(@Open) <> 10 OR DATALENGTH(@Close) <> 10
        OR @Open COLLATE Latin1_General_100_BIN2 NOT LIKE N'[0-2][0-9]:[0-5][0-9]'
        OR @Close COLLATE Latin1_General_100_BIN2 NOT LIKE N'[0-2][0-9]:[0-5][0-9]'
        OR TRY_CONVERT(time(0), @Open) IS NULL OR TRY_CONVERT(time(0), @Close) IS NULL
        OR TRY_CONVERT(time(0), @Open) >= TRY_CONVERT(time(0), @Close)
        THROW 50006, 'Enter valid office hours with opening before closing.', 1;

    IF EXISTS (
        SELECT 1 FROM #submitted AS s
        JOIN (VALUES (N'FollowUpMonths', 1, 24), (N'BpGoalSystolic', 50, 300), (N'BpGoalDiastolic', 20, 200))
            AS limits (SettingKey, Minimum, Maximum) ON limits.SettingKey = s.SettingKey
        CROSS APPLY (VALUES (TRY_CONVERT(int, s.SettingValue))) AS n (Number)
        WHERE n.Number IS NULL OR n.Number NOT BETWEEN limits.Minimum AND limits.Maximum
            OR s.SettingValue COLLATE Latin1_General_100_BIN2 LIKE N'%[^0-9]%'
            OR DATALENGTH(s.SettingValue) <> DATALENGTH(CONVERT(nvarchar(11), n.Number))
    )
        THROW 50006, 'Enter valid blood pressure goals and follow-up months.', 1;
    IF (SELECT CONVERT(int, SettingValue) FROM #submitted WHERE SettingKey = N'BpGoalDiastolic')
        >= (SELECT CONVERT(int, SettingValue) FROM #submitted WHERE SettingKey = N'BpGoalSystolic')
        THROW 50006, 'The diastolic goal must be below the systolic goal.', 1;

    DECLARE @Version binary(32);
    BEGIN TRANSACTION;
        SELECT SettingKey, SettingValue, ValidFrom, ModifiedByStaffUserId
        INTO #settings FROM app.vw_EditablePracticeSetting WITH (UPDLOCK, HOLDLOCK);
        IF @@ROWCOUNT <> 7
            THROW 50005, 'Practice settings are unavailable.', 1;
        SET @Version = HASHBYTES('SHA2_256', (SELECT * FROM #settings ORDER BY SettingKey FOR JSON PATH));
        IF @ExpectedVersion IS NULL OR @ExpectedVersion <> @Version
            THROW 50004, 'The settings changed since you opened them. Reload and try again.', 1;

        EXEC app.usp_WriteAudit @ActingUserId = @ActingUserId, @EventType = 'Update', @ClientIp = @ClientIp,
             @ObjectType = 'PracticeSetting';
        UPDATE s
        SET SettingValue = v.SettingValue, ModifiedByStaffUserId = @ActingUserId,
            ChangeReason = N'PracticeSettingsSave'
        FROM app.PracticeSetting AS s
        JOIN #submitted AS v ON v.SettingKey = s.SettingKey COLLATE Latin1_General_100_BIN2
        WHERE CONVERT(varbinary(max), s.SettingValue) <> CONVERT(varbinary(max), v.SettingValue);
    COMMIT TRANSACTION;
END;
GO
