-- Permission matrix (NFR-05, NFR-11; 45 CFR 164.308(a)(4), 164.312(a)(1), 164.502(b)).
-- Run as sa, against db_lab2_test only. Safe to run again.
--
-- The matrix below is typed from the design's grant matrix, not read from 50_grants.sql, so the two
-- check each other. Columns, left to right: Provider, Nurse, Medical Assistant, Front Desk,
-- Billing, Practice Manager, System Admin. 1 = may execute.
SET NOCOUNT ON;
IF DB_NAME() <> N'db_lab2_test' THROW 50100, 'Tests run only in db_lab2_test.', 1;
GO
CREATE TABLE #matrix (ProcName sysname PRIMARY KEY, Allowed char(7) NOT NULL, SchemaName sysname NOT NULL DEFAULT N'api');
INSERT #matrix (ProcName, Allowed) VALUES
    ('usp_Patient_Search',               '1111100'),
    ('usp_Patient_Lookup',               '0000010'),
    ('usp_PracticeSetting_Get',          '0000010'),
    ('usp_PracticeSetting_Save',         '0000010'),
    ('usp_Patient_Get',                  '1111100'),
    ('usp_Patient_Register',             '0001000'),
    ('usp_Patient_UpdateContact',        '0001000'),
    ('usp_Patient_CorrectIdentity',        '0001000'),
    ('usp_Insurance_List',               '0001100'),
    ('usp_Insurance_Save',               '0001000'),
    ('usp_Payer_List',                   '0001100'),
    ('usp_Provider_List',                '0001000'),
    ('usp_Encounter_CheckIn',            '0001000'),
    ('usp_Encounter_CancelCheckIn',            '0001000'),
    ('usp_Encounter_List',               '1111100'),
    ('usp_Encounter_Get',                '1111100'),
    ('usp_Encounter_SetStatus',          '1110000'),
    ('usp_Encounter_TakeOver',           '1000000'),
    ('usp_Encounter_Sign',               '1000000'),
    ('usp_Vitals_Save',                  '0110000'),
    ('usp_Vitals_MarkError',             '0110000'),
    ('usp_Vitals_List',                  '1110000'),
    ('usp_Intake_Get',                   '1110000'),
    ('usp_Intake_Save',                  '0110000'),
    ('usp_Flag_Raise',                   '1110000'),
    ('usp_Flag_List',                    '1110000'),
    ('usp_Flag_Resolve',                 '1100000'),
    ('usp_Note_Save',                    '1000000'),
    ('usp_Note_Get',                     '1100000'),
    ('usp_Addendum_Add',                 '1000000'),
    ('usp_EncounterDiagnosis_Save',      '1000000'),
    ('usp_EncounterDiagnosis_MarkError', '1000000'),
    ('usp_DiagnosisCode_Search',         '1000000'),
    ('usp_Medication_List',              '1110000'),
    ('usp_Medication_Save',              '1100000'),
    ('usp_Medication_History',           '1110000'),
    ('usp_Allergy_List',                 '1110000'),
    ('usp_Allergy_Save',                 '1100000'),
    ('usp_ListReview_Add',               '1100000'),
    ('usp_Problem_List',                 '1110000'),
    ('usp_Problem_Save',                 '1000000'),
    ('usp_Patient_GetSummary',           '1100000'),
    ('usp_Patient_GetRoomingView',       '0010000'),
    ('usp_BreakGlass_Start',             '0110000'),
    ('usp_BreakGlass_GetChart',          '0110000');
INSERT #matrix (ProcName, Allowed, SchemaName) VALUES
    ('usp_FollowUpDue',                  '1100000', N'rpt'),   -- RPT-1
    ('usp_BloodPressureAboveGoal',       '1100000', N'rpt'),   -- RPT-2
    ('usp_BillingEncounters',            '0000100', N'rpt'),   -- RPT-3
    ('usp_EncountersMissingCodes',       '1000100', N'rpt'),   -- RPT-4
    ('usp_VisitVolume',                  '0000010', N'rpt'),   -- RPT-5
    ('usp_AccessByPatient',              '0000010', N'rpt'),   -- RPT-6
    ('usp_AccessByUser',                 '0000010', N'rpt'),   -- RPT-7
    ('usp_SecurityEvents',               '0000011', N'rpt'),   -- RPT-8
    ('usp_PatientExport',                '1000010', N'rpt');   -- RPT-9

-- US-21 and US-27.
INSERT #matrix (ProcName, Allowed) VALUES
    ('usp_Amendment_Record', '1000000'),
    ('usp_Amendment_List',   '1100010'),
    ('usp_Worklist_List',    '1110000');

-- Position 8 is web_app, which may execute no api or rpt procedure.
CREATE TABLE #principals (Position int PRIMARY KEY, UserName sysname, RoleName sysname NULL, StaffId int NULL);
INSERT #principals (Position, UserName, RoleName, StaffId)
SELECT v.Position, v.UserName, v.RoleName, s.id
FROM (VALUES (1, 'rt_provider',  'role_provider',  'mwhitcomb'),
             (2, 'rt_nurse',     'role_nurse',     'jbeck'),
             (3, 'rt_ma',        'role_ma',        'tsalas'),
             (4, 'rt_frontdesk', 'role_frontdesk', 'rfontaine'),
             (5, 'rt_billing',   'role_billing',   'sivers'),
             (6, 'rt_manager',   'role_manager',   'lmercer'),
             (7, 'rt_sysadmin',  'role_sysadmin',  'itcontract'),
             (8, 'web_app',      NULL,             'itcontract')) AS v (Position, UserName, RoleName, StaffName)
JOIN web.StaffUser AS s ON s.username = v.StaffName;
GO
-- 1. The matrix covers every procedure --------------------------------------------------------
IF (SELECT COUNT(*) FROM #principals) = 8
    PRINT 'PASS t10 a staff account exists for every runtime user';
ELSE PRINT 'FAIL t10 missing staff fixtures';
SELECT SCHEMA_NAME(schema_id) COLLATE DATABASE_DEFAULT AS SchemaName, name COLLATE DATABASE_DEFAULT AS ProcName
INTO #found FROM sys.procedures WHERE schema_id IN (SCHEMA_ID(N'api'), SCHEMA_ID(N'rpt'));
IF NOT EXISTS (SELECT SchemaName, ProcName FROM #found EXCEPT SELECT SchemaName, ProcName FROM #matrix)
AND NOT EXISTS (SELECT SchemaName, ProcName FROM #matrix EXCEPT SELECT SchemaName, ProcName FROM #found)
    PRINT 'PASS t10 the matrix lists exactly the api and rpt procedures that exist';
ELSE PRINT 'FAIL t10 procedures and matrix differ';
GO
-- 2. The grants in the database are exactly the matrix, with nothing extra --------------------
CREATE TABLE #expected (Grantee sysname, Securable nvarchar(260), Permission nvarchar(128), State nvarchar(60));
INSERT #expected
SELECT p.RoleName, m.SchemaName + N'.' + m.ProcName, N'EXECUTE', N'GRANT'
FROM #matrix AS m JOIN #principals AS p ON p.Position <= 7 AND SUBSTRING(m.Allowed, p.Position, 1) = '1';
INSERT #expected VALUES
    (N'web_app', N'audit.usp_LogSecurityEvent', N'EXECUTE', N'GRANT'),
    (N'web_app', N'web.StaffUser',              N'DELETE',  N'DENY'),
    (N'web_app', N'web.StaffUser(RoleCode)',    N'UPDATE',  N'DENY'),
    (N'web_app', N'SCHEMA web',                 N'SELECT',  N'GRANT'),
    (N'web_app', N'SCHEMA web',                 N'INSERT',  N'GRANT'),
    (N'web_app', N'SCHEMA web',                 N'UPDATE',  N'GRANT'),
    (N'web_app', N'SCHEMA web',                 N'DELETE',  N'GRANT');

SELECT USER_NAME(d.grantee_principal_id) COLLATE DATABASE_DEFAULT AS Grantee,
       CAST(CASE d.class
                WHEN 1 THEN OBJECT_SCHEMA_NAME(d.major_id) + N'.' + OBJECT_NAME(d.major_id)
                            + CASE WHEN d.minor_id > 0 THEN N'(' + COL_NAME(d.major_id, d.minor_id) + N')' ELSE N'' END
                WHEN 3 THEN N'SCHEMA ' + SCHEMA_NAME(d.major_id)
                ELSE d.class_desc
            END AS nvarchar(260)) COLLATE DATABASE_DEFAULT AS Securable,
       CAST(d.permission_name AS nvarchar(128)) COLLATE DATABASE_DEFAULT AS Permission,
       CAST(d.state_desc AS nvarchar(60)) COLLATE DATABASE_DEFAULT AS State
INTO #actual
FROM sys.database_permissions AS d
WHERE NOT (d.class = 0 AND d.permission_name = 'CONNECT')
  AND (   USER_NAME(d.grantee_principal_id) LIKE N'rt[_]%'
       OR USER_NAME(d.grantee_principal_id) LIKE N'role[_]%'
       OR USER_NAME(d.grantee_principal_id) = N'web_app'
       -- public must hold nothing on this application's own objects
       OR (d.grantee_principal_id = 0 AND d.class = 1
           AND EXISTS (SELECT 1 FROM sys.objects AS o WHERE o.object_id = d.major_id AND o.is_ms_shipped = 0))
       OR (d.grantee_principal_id = 0 AND d.class = 3
           AND SCHEMA_NAME(d.major_id) IN (N'web', N'clinical', N'history', N'audit', N'ref', N'app', N'api', N'rpt')));

DECLARE @line nvarchar(600) = (SELECT TOP (1) CONCAT(Grantee, N' ', State, N' ', Permission, N' ', Securable)
                               FROM (SELECT * FROM #actual EXCEPT SELECT * FROM #expected) AS x);
IF @line IS NULL PRINT 'PASS t10 no permission exists beyond the matrix';
ELSE PRINT CONCAT(N'FAIL t10 unexpected permission: ', @line);
SET @line = (SELECT TOP (1) CONCAT(Grantee, N' ', State, N' ', Permission, N' ', Securable)
             FROM (SELECT * FROM #expected EXCEPT SELECT * FROM #actual) AS x);
IF @line IS NULL PRINT 'PASS t10 every permission in the matrix is granted';
ELSE PRINT CONCAT(N'FAIL t10 missing permission: ', @line);

-- Each runtime user belongs to exactly its own role; none has a built-in database role.
IF NOT EXISTS (
    SELECT UserName, RoleName FROM #principals WHERE RoleName IS NOT NULL
    EXCEPT
    SELECT USER_NAME(member_principal_id) COLLATE DATABASE_DEFAULT, USER_NAME(role_principal_id) COLLATE DATABASE_DEFAULT
    FROM sys.database_role_members)
AND (SELECT COUNT(*) FROM sys.database_role_members AS r
     JOIN #principals AS p ON p.UserName = USER_NAME(r.member_principal_id) COLLATE DATABASE_DEFAULT) = 7
AND NOT EXISTS (SELECT 1 FROM sys.database_role_members WHERE USER_NAME(member_principal_id) LIKE N'role[_]%')
    PRINT 'PASS t10 each runtime user is in exactly one role, and web_app is in none';
ELSE PRINT 'FAIL t10 role membership';
GO
-- 3. No runtime user can touch a table or view directly --------------------------------------
CREATE TABLE #objects (FullName nvarchar(300), SchemaName sysname);
INSERT #objects
SELECT QUOTENAME(SCHEMA_NAME(schema_id)) + N'.' + QUOTENAME(name), SCHEMA_NAME(schema_id)
FROM sys.objects WHERE type IN ('U', 'V') AND is_ms_shipped = 0;

-- HAS_PERMS_BY_NAME reports INSERT on temporal history tables for everyone while versioning is on,
-- although no grant exists and the engine refuses every such insert (error 13559). With versioning
-- off, the same check returns 0 and the insert raises 229. So that one pair is tested by trying it.
DECLARE @pos int = 1, @user sysname, @n int, @error int, @batch nvarchar(max);
WHILE @pos <= 8
BEGIN
    SELECT @user = UserName FROM #principals WHERE Position = @pos;
    SET @batch = N'EXECUTE AS USER = ' + QUOTENAME(@user, '''') + N';
        SELECT @n = COUNT(*) FROM #objects AS o
        CROSS JOIN (VALUES (''SELECT''), (''INSERT''), (''UPDATE''), (''DELETE'')) AS a (Action)
        WHERE HAS_PERMS_BY_NAME(o.FullName, ''OBJECT'', a.Action) = 1
          AND NOT (USER_NAME() = N''web_app'' AND o.SchemaName = N''web'')
          AND NOT (a.Action = ''INSERT'' AND o.SchemaName = N''history'');
        REVERT;';
    EXEC sys.sp_executesql @batch, N'@n int OUTPUT', @n = @n OUTPUT;

    SET @batch = N'EXECUTE AS USER = ' + QUOTENAME(@user, '''') + N';
        INSERT history.Vitals DEFAULT VALUES;';
    SET @error = 0;
    BEGIN TRY
        EXEC sys.sp_executesql @batch;
    END TRY
    BEGIN CATCH
        SET @error = ERROR_NUMBER();
    END CATCH;

    IF @n = 0 AND @error IN (229, 13559)
        PRINT CONCAT(N'PASS t10 ', @user, N' has no direct table or view access',
                     CASE WHEN @user = N'web_app' THEN N' outside web' ELSE N'' END);
    ELSE PRINT CONCAT(N'FAIL t10 ', @user, N' direct permissions: ', @n, N', history insert error ', @error);
    SET @pos += 1;
END;
GO
-- 4. Every cell, by calling it ----------------------------------------------------------------
-- Allowed cells use a real staff ID of that role and empty or match-nothing arguments: the call must get past both
-- the grant (not 229) and the procedure's own role check (not 50001). Refused cells must raise 229.

-- Running the impersonation inside a procedure guarantees it ends when the procedure returns.
CREATE OR ALTER PROCEDURE #try_as @batch nvarchar(max), @error int OUTPUT
AS
BEGIN
    SET @error = 0;
    BEGIN TRY
        EXEC sys.sp_executesql @batch;
    END TRY
    BEGIN CATCH
        SET @error = ERROR_NUMBER();
    END CATCH;
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
END;
GO
-- Reading a break-glass chart needs a grant of its own, so the two roles that may get one for a
-- patient ID that doesn't exist: the call passes every check and returns nothing.
CREATE TABLE #grants (StaffId int PRIMARY KEY, BreakGlassId bigint);
INSERT audit.BreakGlassAccess (StaffUserId, PatientId, Reason, ExpiresAtUtc)
SELECT StaffId, -1, N'Permission test fixture', DATEADD(hour, 1, SYSUTCDATETIME())
FROM #principals WHERE Position IN (2, 3);
INSERT #grants
SELECT StaffUserId, MAX(BreakGlassId) FROM audit.BreakGlassAccess WHERE PatientId = -1 GROUP BY StaffUserId;
GO
DECLARE @proc sysname, @allowed char(7), @pos int, @user sysname, @staff int, @args nvarchar(max),
        @batch nvarchar(max), @error int, @expect bit, @bad int, @cells int = 0, @failed int = 0, @schema sysname;
DECLARE procs CURSOR LOCAL FAST_FORWARD FOR SELECT SchemaName, ProcName, Allowed FROM #matrix ORDER BY SchemaName, ProcName;
OPEN procs;
FETCH NEXT FROM procs INTO @schema, @proc, @allowed;
WHILE @@FETCH_STATUS = 0
BEGIN
    SET @pos = 1;
    SET @bad = 0;
    WHILE @pos <= 8
    BEGIN
        SELECT @user = UserName, @staff = StaffId FROM #principals WHERE Position = @pos;
        SET @expect = CASE WHEN @pos <= 7 AND SUBSTRING(@allowed, @pos, 1) = '1' THEN 1 ELSE 0 END;
        -- Reports given empty arguments would print thousands of rows, so their filters match nothing.
        SELECT @args = STRING_AGG(CAST(CONCAT(name, N' = ',
                   CASE WHEN name = N'@ActingUserId' THEN CONVERT(nvarchar(12), @staff)
                        WHEN @schema = N'rpt' AND name = N'@ProviderStaffUserId' THEN N'-1'
                        WHEN @schema = N'rpt' AND name IN (N'@FromDate', N'@ToDate') THEN N'''19000101'''
                        ELSE N'NULL' END) AS nvarchar(max)), N', ')
        FROM sys.parameters WHERE object_id = OBJECT_ID(@schema + N'.' + @proc) AND is_output = 0;
        IF @proc = N'usp_BreakGlass_GetChart'
            SET @args = CONCAT(N'@ActingUserId = ', @staff, N', @PatientId = -1, @BreakGlassId = ',
                               ISNULL((SELECT BreakGlassId FROM #grants WHERE StaffId = @staff), 0));
        SET @batch = N'EXECUTE AS USER = ' + QUOTENAME(@user, '''') + N'; EXEC ' + QUOTENAME(@schema) + N'.' + QUOTENAME(@proc) + N' ' + @args + N';';
        EXEC #try_as @batch = @batch, @error = @error OUTPUT;
        IF USER_NAME() <> N'dbo'
            THROW 50101, 'The test did not return to its own user; results after this point are meaningless.', 1;

        IF NOT (   (@expect = 1 AND @error IN (0, 515, 547, 50003, 50004, 50005, 50006))
                OR (@expect = 0 AND @error = 229))
        BEGIN
            PRINT CONCAT(N'FAIL t10 ', @user, N' on ', @proc, N': expected ',
                         CASE WHEN @expect = 1 THEN N'allowed' ELSE N'229' END, N', got ', @error);
            SET @bad += 1;
        END;
        SET @cells += 1;
        SET @pos += 1;
    END;
    SET @failed += @bad;
    IF @bad = 0 PRINT CONCAT(N'PASS t10 ', @proc, N': allowed and refused exactly as the matrix says');
    FETCH NEXT FROM procs INTO @schema, @proc, @allowed;
END;
CLOSE procs;
DEALLOCATE procs;
IF @failed = 0 PRINT CONCAT(N'PASS t10 ', @cells, N' cells checked by execution');
ELSE PRINT CONCAT(N'FAIL t10 ', @failed, N' of ', @cells, N' cells wrong');
GO
