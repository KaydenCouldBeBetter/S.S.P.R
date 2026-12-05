-- Run as deploy. Practice configuration (US-30), versioned like the clinical tables.
SET NOCOUNT ON;
GO
IF OBJECT_ID(N'app.PracticeSetting', N'U') IS NULL
CREATE TABLE app.PracticeSetting (
    SettingKey            varchar(50)   NOT NULL CONSTRAINT PK_PracticeSetting PRIMARY KEY,
    SettingValue          nvarchar(400) NOT NULL,
    Description           nvarchar(200) NULL,
    ModifiedByStaffUserId int           NOT NULL CONSTRAINT FK_PracticeSetting_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason          nvarchar(200) NULL,
    ValidFrom             datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo               datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo)
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.PracticeSetting));
GO
