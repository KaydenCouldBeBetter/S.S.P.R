-- Run as deploy AFTER Django migrate, because clinical tables reference web.StaffUser.
SET NOCOUNT ON;
GO
CREATE TABLE clinical.SpikeItem (
    ItemId                int IDENTITY(1,1) NOT NULL CONSTRAINT PK_SpikeItem PRIMARY KEY,
    Dose                  decimal(9,3) NOT NULL,
    ModifiedByStaffUserId int NOT NULL CONSTRAINT FK_SpikeItem_StaffUser REFERENCES web.StaffUser (id),
    ChangeReason          nvarchar(200) NULL,
    ValidFrom             datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo               datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo)
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.SpikeItem));
GO
CREATE TABLE audit.SpikeAudit (
    AuditId       bigint IDENTITY(1,1) NOT NULL CONSTRAINT PK_SpikeAudit PRIMARY KEY,
    OccurredAtUtc datetime2(3) NOT NULL CONSTRAINT DF_SpikeAudit_At DEFAULT SYSUTCDATETIME(),
    StaffUserId   int NULL,
    EventType     varchar(24) NOT NULL,
    Outcome       varchar(8)  NOT NULL
) WITH (LEDGER = ON (APPEND_ONLY = ON));
GO
CREATE OR ALTER PROCEDURE api.usp_Spike_ReadItems
    @ActingUserId int
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    -- A denial row written inside a caller's transaction would vanish on rollback.
    IF @@TRANCOUNT > 0
        THROW 50002, 'api procedures must not be called inside a transaction.', 1;

    IF NOT EXISTS (
        SELECT 1 FROM web.StaffUser
        WHERE id = @ActingUserId AND is_active = 1
          AND (   (RoleCode = 'Nurse'     AND IS_ROLEMEMBER('role_nurse') = 1)
               OR (RoleCode = 'FrontDesk' AND IS_ROLEMEMBER('role_frontdesk') = 1)))
    BEGIN
        INSERT audit.SpikeAudit (StaffUserId, EventType, Outcome)
        VALUES (@ActingUserId, 'AccessDenied', 'Denied');      -- commits on its own
        THROW 50001, 'Access denied.', 1;
    END;

    BEGIN TRANSACTION;                                          -- no audit row, no data
        INSERT audit.SpikeAudit (StaffUserId, EventType, Outcome)
        VALUES (@ActingUserId, 'View', 'Success');
        SELECT ItemId, Dose FROM clinical.SpikeItem;
    COMMIT TRANSACTION;
END;
GO
GRANT EXECUTE ON OBJECT::api.usp_Spike_ReadItems TO role_nurse;
DENY DELETE ON OBJECT::web.StaffUser TO web_app;
GO
INSERT clinical.SpikeItem (Dose, ModifiedByStaffUserId, ChangeReason)
SELECT 10, id, N'start' FROM web.StaffUser WHERE username = 'spike_nurse';
GO
