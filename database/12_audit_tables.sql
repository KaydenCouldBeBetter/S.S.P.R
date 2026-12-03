-- Run as deploy. Append-only ledger tables: the engine accepts INSERT only, even from dbo,
-- and its hash chain shows tampering (45 CFR 164.312(b)).
-- No foreign keys, on purpose: an audit insert must not depend on another table's state.
-- Times are UTC.
SET NOCOUNT ON;
GO
IF OBJECT_ID(N'audit.AuditEvent', N'U') IS NULL
CREATE TABLE audit.AuditEvent (
    AuditEventId  bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_AuditEvent PRIMARY KEY,
    OccurredAtUtc datetime2(3)  NOT NULL CONSTRAINT DF_AuditEvent_OccurredAt DEFAULT SYSUTCDATETIME(),
    StaffUserId   int           NULL,
    Username      nvarchar(150) NULL,   -- snapshot at the time of the event
    RoleCode      varchar(20)   NULL,   -- snapshot at the time of the event
    EventType     varchar(24)   NOT NULL,
    PatientId     int           NULL,
    ObjectType    varchar(30)   NULL,
    ObjectId      bigint        NULL,
    Outcome       varchar(8)    NOT NULL,
    Detail        nvarchar(400) NULL,   -- staff-typed reasons and report filters only; never search terms
    ClientIp      varchar(45)   NULL,
    CONSTRAINT CK_AuditEvent_EventType CHECK (EventType IN (
        'SignIn', 'SignInFailed', 'Lockout', 'SignOut', 'MfaEnrolled',
        'AccountCreated', 'AccountDisabled', 'AccountChanged', 'PasswordReset',
        'Search', 'View', 'Create', 'Update', 'ReportRun', 'Export',
        'BreakGlass', 'DuplicateOverride', 'EncounterTakeover', 'AccessDenied')),
    CONSTRAINT CK_AuditEvent_Outcome CHECK (Outcome IN ('Success', 'Denied', 'Failure'))
) WITH (LEDGER = ON (APPEND_ONLY = ON));
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_AuditEvent_Patient' AND object_id = OBJECT_ID(N'audit.AuditEvent'))
    CREATE INDEX IX_AuditEvent_Patient ON audit.AuditEvent (PatientId, OccurredAtUtc);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_AuditEvent_User' AND object_id = OBJECT_ID(N'audit.AuditEvent'))
    CREATE INDEX IX_AuditEvent_User ON audit.AuditEvent (StaffUserId, OccurredAtUtc);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_AuditEvent_Type' AND object_id = OBJECT_ID(N'audit.AuditEvent'))
    CREATE INDEX IX_AuditEvent_Type ON audit.AuditEvent (EventType, OccurredAtUtc);
GO
IF OBJECT_ID(N'audit.BreakGlassAccess', N'U') IS NULL
CREATE TABLE audit.BreakGlassAccess (
    BreakGlassId bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_BreakGlassAccess PRIMARY KEY,
    StaffUserId  int           NOT NULL,
    PatientId    int           NOT NULL,
    Reason       nvarchar(400) NOT NULL,
    StartedAtUtc datetime2(0)  NOT NULL CONSTRAINT DF_BreakGlassAccess_StartedAt DEFAULT SYSUTCDATETIME(),
    ExpiresAtUtc datetime2(0)  NOT NULL,
    CONSTRAINT CK_BreakGlassAccess_Reason CHECK (LEN(LTRIM(RTRIM(Reason))) >= 10),
    CONSTRAINT CK_BreakGlassAccess_Expiry CHECK (ExpiresAtUtc > StartedAtUtc)
) WITH (LEDGER = ON (APPEND_ONLY = ON));
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_BreakGlassAccess_Active' AND object_id = OBJECT_ID(N'audit.BreakGlassAccess'))
    CREATE INDEX IX_BreakGlassAccess_Active ON audit.BreakGlassAccess (StaffUserId, PatientId, ExpiresAtUtc);
GO
