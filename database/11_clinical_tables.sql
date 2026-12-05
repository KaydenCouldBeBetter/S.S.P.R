-- Run as deploy, after Django migrate (foreign keys point at web.StaffUser) and 10_ref_tables.
-- "Temporal" tables keep every past row version in the history schema; the engine does the copying.
-- ModifiedByStaffUserId and ChangeReason record who and why, which temporal tables don't.
-- Nothing here is ever deleted: wrong entries change Status instead.
-- Times are UTC.
SET NOCOUNT ON;
GO
IF NOT EXISTS (SELECT 1 FROM sys.sequences WHERE object_id = OBJECT_ID(N'clinical.seq_MRN'))
    CREATE SEQUENCE clinical.seq_MRN AS int START WITH 1 INCREMENT BY 1;
GO

-- Patient --------------------------------------------------------------------------------------
IF OBJECT_ID(N'clinical.Patient', N'U') IS NULL
CREATE TABLE clinical.Patient (
    PatientId      int IDENTITY(1,1) NOT NULL CONSTRAINT PK_Patient PRIMARY KEY,
    MRN            varchar(12)   NOT NULL
        CONSTRAINT DF_Patient_MRN DEFAULT ('HP' + RIGHT('0000000' + CONVERT(varchar(10), NEXT VALUE FOR clinical.seq_MRN), 7))
        CONSTRAINT UQ_Patient_MRN UNIQUE,
    FirstName      nvarchar(50)  NOT NULL,
    MiddleName     nvarchar(50)  NULL,
    LastName       nvarchar(60)  NOT NULL,
    DateOfBirth    date          NOT NULL,
    SexAtBirth     char(1)       NOT NULL,
    AddressLine1   nvarchar(100) NOT NULL,
    AddressLine2   nvarchar(100) NULL,
    City           nvarchar(60)  NOT NULL,
    StateCode      char(2)       NOT NULL,
    PostalCode     varchar(10)   NOT NULL,
    Phone          varchar(10)   NOT NULL,
    IsActive       bit           NOT NULL CONSTRAINT DF_Patient_IsActive DEFAULT 1,
    InactiveReason nvarchar(200) NULL,
    RowVer         rowversion    NOT NULL,
    ModifiedByStaffUserId int    NOT NULL CONSTRAINT FK_Patient_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason   nvarchar(200) NULL,
    ValidFrom      datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo        datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo),
    CONSTRAINT CK_Patient_FirstName CHECK (LEN(FirstName) > 0),
    CONSTRAINT CK_Patient_LastName CHECK (LEN(LastName) > 0),
    CONSTRAINT CK_Patient_DateOfBirth CHECK (DateOfBirth >= '19000101' AND DateOfBirth <= CONVERT(date, GETUTCDATE())),
    CONSTRAINT CK_Patient_SexAtBirth CHECK (SexAtBirth IN ('F', 'M', 'X', 'U')),
    -- Binary collation so lower-case letters don't pass.
    CONSTRAINT CK_Patient_StateCode CHECK (StateCode COLLATE Latin1_General_BIN2 LIKE '[A-Z][A-Z]'),
    CONSTRAINT CK_Patient_PostalCode CHECK (PostalCode LIKE '[0-9][0-9][0-9][0-9][0-9]'
        OR PostalCode LIKE '[0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9]'),
    CONSTRAINT CK_Patient_Phone CHECK (Phone LIKE '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]')
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.Patient));
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Patient_Name_DOB' AND object_id = OBJECT_ID(N'clinical.Patient'))
    CREATE INDEX IX_Patient_Name_DOB ON clinical.Patient (LastName, FirstName, DateOfBirth);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Patient_DOB' AND object_id = OBJECT_ID(N'clinical.Patient'))
    CREATE INDEX IX_Patient_DOB ON clinical.Patient (DateOfBirth);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Patient_Phone' AND object_id = OBJECT_ID(N'clinical.Patient'))
    CREATE INDEX IX_Patient_Phone ON clinical.Patient (Phone);
GO

-- Insurance ------------------------------------------------------------------------------------
IF OBJECT_ID(N'clinical.PatientInsurance', N'U') IS NULL
CREATE TABLE clinical.PatientInsurance (
    InsuranceId            int IDENTITY(1,1) NOT NULL CONSTRAINT PK_PatientInsurance PRIMARY KEY,
    PatientId              int          NOT NULL CONSTRAINT FK_PatientInsurance_Patient REFERENCES clinical.Patient (PatientId),
    PayerId                int          NOT NULL CONSTRAINT FK_PatientInsurance_Payer REFERENCES ref.Payer (PayerId),
    MemberId               varchar(30)  NOT NULL,
    GroupNumber            varchar(30)  NULL,
    SubscriberRelationship varchar(10)  NOT NULL,
    CoverageRank           tinyint      NOT NULL,
    EffectiveDate          date         NOT NULL,
    EndDate                date         NULL,
    IsActive               bit          NOT NULL CONSTRAINT DF_PatientInsurance_IsActive DEFAULT 1,
    ModifiedByStaffUserId  int          NOT NULL CONSTRAINT FK_PatientInsurance_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason           nvarchar(200) NULL,
    ValidFrom              datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo                datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo),
    CONSTRAINT CK_PatientInsurance_Relationship CHECK (SubscriberRelationship IN ('Self', 'Spouse', 'Child', 'Other')),
    CONSTRAINT CK_PatientInsurance_Rank CHECK (CoverageRank IN (1, 2)),
    CONSTRAINT CK_PatientInsurance_Dates CHECK (EndDate >= EffectiveDate)
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.PatientInsurance));
GO
-- A patient can't have two active primary (or two active secondary) plans.
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_PatientInsurance_ActiveRank' AND object_id = OBJECT_ID(N'clinical.PatientInsurance'))
    CREATE UNIQUE INDEX UX_PatientInsurance_ActiveRank ON clinical.PatientInsurance (PatientId, CoverageRank) WHERE IsActive = 1;
GO

-- Encounter ------------------------------------------------------------------------------------
IF OBJECT_ID(N'clinical.Encounter', N'U') IS NULL
CREATE TABLE clinical.Encounter (
    EncounterId            int IDENTITY(1,1) NOT NULL CONSTRAINT PK_Encounter PRIMARY KEY,
    PatientId              int            NOT NULL CONSTRAINT FK_Encounter_Patient REFERENCES clinical.Patient (PatientId),
    ProviderStaffUserId    int            NOT NULL CONSTRAINT FK_Encounter_Provider REFERENCES web.StaffUser (id),
    CheckInAt              datetime2(0)   NOT NULL CONSTRAINT DF_Encounter_CheckInAt DEFAULT SYSUTCDATETIME(),
    CheckedInByStaffUserId int            NOT NULL CONSTRAINT FK_Encounter_CheckedInBy REFERENCES web.StaffUser (id),
    Status                 varchar(12)    NOT NULL CONSTRAINT DF_Encounter_Status DEFAULT 'CheckedIn',
    ChiefComplaint         nvarchar(500)  NULL,
    IntakeNotes            nvarchar(2000) NULL,
    SignedAt               datetime2(0)   NULL,
    SignedByStaffUserId    int            NULL CONSTRAINT FK_Encounter_SignedBy REFERENCES web.StaffUser (id),
    ModifiedByStaffUserId  int            NOT NULL CONSTRAINT FK_Encounter_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason           nvarchar(200)  NULL,
    ValidFrom              datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo                datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo),
    CONSTRAINT CK_Encounter_Status CHECK (Status IN ('CheckedIn', 'Roomed', 'InProgress', 'Signed', 'Cancelled')),
    -- Status is Signed exactly when both signature columns are set.
    CONSTRAINT CK_Encounter_Signature CHECK (
           (Status =  'Signed' AND SignedAt IS NOT NULL AND SignedByStaffUserId IS NOT NULL)
        OR (Status <> 'Signed' AND SignedAt IS NULL     AND SignedByStaffUserId IS NULL))
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.Encounter));
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Encounter_Patient' AND object_id = OBJECT_ID(N'clinical.Encounter'))
    CREATE INDEX IX_Encounter_Patient ON clinical.Encounter (PatientId, CheckInAt);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Encounter_Provider' AND object_id = OBJECT_ID(N'clinical.Encounter'))
    CREATE INDEX IX_Encounter_Provider ON clinical.Encounter (ProviderStaffUserId, CheckInAt);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Encounter_Status' AND object_id = OBJECT_ID(N'clinical.Encounter'))
    CREATE INDEX IX_Encounter_Status ON clinical.Encounter (Status, CheckInAt);
GO

-- Visit note: one per encounter, apart from the header because Front Desk and Billing never see it.
IF OBJECT_ID(N'clinical.EncounterNote', N'U') IS NULL
CREATE TABLE clinical.EncounterNote (
    EncounterId           int           NOT NULL CONSTRAINT PK_EncounterNote PRIMARY KEY
        CONSTRAINT FK_EncounterNote_Encounter REFERENCES clinical.Encounter (EncounterId),
    NoteText              nvarchar(max) NULL,
    Assessment            nvarchar(max) NULL,
    PlanText              nvarchar(max) NULL,
    RowVer                rowversion    NOT NULL,
    ModifiedByStaffUserId int           NOT NULL CONSTRAINT FK_EncounterNote_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason          nvarchar(200) NULL,
    ValidFrom             datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo               datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo)
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.EncounterNote));
GO

-- Addendum: insert-only. A signed note is corrected by adding one of these.
IF OBJECT_ID(N'clinical.EncounterAddendum', N'U') IS NULL
CREATE TABLE clinical.EncounterAddendum (
    AddendumId           int IDENTITY(1,1) NOT NULL CONSTRAINT PK_EncounterAddendum PRIMARY KEY,
    EncounterId          int            NOT NULL CONSTRAINT FK_EncounterAddendum_Encounter REFERENCES clinical.Encounter (EncounterId),
    AddendumText         nvarchar(4000) NOT NULL,
    CreatedAtUtc         datetime2(0)   NOT NULL CONSTRAINT DF_EncounterAddendum_CreatedAt DEFAULT SYSUTCDATETIME(),
    CreatedByStaffUserId int            NOT NULL CONSTRAINT FK_EncounterAddendum_CreatedBy REFERENCES web.StaffUser (id),
    CONSTRAINT CK_EncounterAddendum_Text CHECK (LEN(AddendumText) > 0)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_EncounterAddendum_Encounter' AND object_id = OBJECT_ID(N'clinical.EncounterAddendum'))
    CREATE INDEX IX_EncounterAddendum_Encounter ON clinical.EncounterAddendum (EncounterId);
GO

-- Diagnosis codes on an encounter --------------------------------------------------------------
IF OBJECT_ID(N'clinical.EncounterDiagnosis', N'U') IS NULL
CREATE TABLE clinical.EncounterDiagnosis (
    EncounterId           int           NOT NULL CONSTRAINT FK_EncounterDiagnosis_Encounter REFERENCES clinical.Encounter (EncounterId),
    DiagnosisCode         varchar(8)    NOT NULL CONSTRAINT FK_EncounterDiagnosis_Code REFERENCES ref.DiagnosisCode (Code),
    [Sequence]            tinyint       NOT NULL,
    Status                varchar(16)   NOT NULL CONSTRAINT DF_EncounterDiagnosis_Status DEFAULT 'Active',
    ModifiedByStaffUserId int           NOT NULL CONSTRAINT FK_EncounterDiagnosis_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason          nvarchar(200) NULL,
    ValidFrom             datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo               datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo),
    CONSTRAINT PK_EncounterDiagnosis PRIMARY KEY (EncounterId, DiagnosisCode),
    CONSTRAINT CK_EncounterDiagnosis_Sequence CHECK ([Sequence] BETWEEN 1 AND 12),
    CONSTRAINT CK_EncounterDiagnosis_Status CHECK (Status IN ('Active', 'EnteredInError')),
    CONSTRAINT CK_EncounterDiagnosis_ErrorReason CHECK (Status <> 'EnteredInError' OR LEN(ISNULL(ChangeReason, N'')) > 0)
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.EncounterDiagnosis));
GO
-- Sequence numbers are unique among active codes only, so a code marked in error frees its position.
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_EncounterDiagnosis_ActiveSequence' AND object_id = OBJECT_ID(N'clinical.EncounterDiagnosis'))
    CREATE UNIQUE INDEX UX_EncounterDiagnosis_ActiveSequence ON clinical.EncounterDiagnosis (EncounterId, [Sequence]) WHERE Status = 'Active';
GO

-- Vitals ---------------------------------------------------------------------------------------
-- The ranges reject impossible values. Warnings for abnormal but possible values belong to the app.
IF OBJECT_ID(N'clinical.Vitals', N'U') IS NULL
CREATE TABLE clinical.Vitals (
    VitalsId              int IDENTITY(1,1) NOT NULL CONSTRAINT PK_Vitals PRIMARY KEY,
    EncounterId           int          NOT NULL CONSTRAINT FK_Vitals_Encounter REFERENCES clinical.Encounter (EncounterId),
    TakenAt               datetime2(0) NOT NULL CONSTRAINT DF_Vitals_TakenAt DEFAULT SYSUTCDATETIME(),
    SystolicMmHg          smallint     NULL,
    DiastolicMmHg         smallint     NULL,
    PulseBpm              smallint     NULL,
    TempF                 decimal(4,1) NULL,
    WeightLb              decimal(5,1) NULL,
    HeightIn              decimal(4,1) NULL,
    SpO2Pct               tinyint      NULL,
    TakenByStaffUserId    int          NOT NULL CONSTRAINT FK_Vitals_TakenBy REFERENCES web.StaffUser (id),
    Status                varchar(16)  NOT NULL CONSTRAINT DF_Vitals_Status DEFAULT 'Active',
    ModifiedByStaffUserId int          NOT NULL CONSTRAINT FK_Vitals_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason          nvarchar(200) NULL,
    ValidFrom             datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo               datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo),
    CONSTRAINT CK_Vitals_Systolic CHECK (SystolicMmHg BETWEEN 50 AND 300),
    CONSTRAINT CK_Vitals_Diastolic CHECK (DiastolicMmHg BETWEEN 20 AND 200),
    CONSTRAINT CK_Vitals_Pulse CHECK (PulseBpm BETWEEN 20 AND 250),
    CONSTRAINT CK_Vitals_Temp CHECK (TempF BETWEEN 90.0 AND 110.0),
    CONSTRAINT CK_Vitals_Weight CHECK (WeightLb BETWEEN 1.0 AND 1000.0),
    CONSTRAINT CK_Vitals_Height CHECK (HeightIn BETWEEN 10.0 AND 96.0),
    CONSTRAINT CK_Vitals_SpO2 CHECK (SpO2Pct BETWEEN 50 AND 100),
    CONSTRAINT CK_Vitals_BloodPressure CHECK (
           (SystolicMmHg IS NULL AND DiastolicMmHg IS NULL)
        OR (SystolicMmHg IS NOT NULL AND DiastolicMmHg IS NOT NULL AND SystolicMmHg > DiastolicMmHg)),
    CONSTRAINT CK_Vitals_AnyMeasurement CHECK (
           SystolicMmHg IS NOT NULL OR PulseBpm IS NOT NULL OR TempF IS NOT NULL
        OR WeightLb IS NOT NULL OR HeightIn IS NOT NULL OR SpO2Pct IS NOT NULL),
    CONSTRAINT CK_Vitals_Status CHECK (Status IN ('Active', 'EnteredInError')),
    CONSTRAINT CK_Vitals_ErrorReason CHECK (Status <> 'EnteredInError' OR LEN(ISNULL(ChangeReason, N'')) > 0)
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.Vitals));
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Vitals_Encounter' AND object_id = OBJECT_ID(N'clinical.Vitals'))
    CREATE INDEX IX_Vitals_Encounter ON clinical.Vitals (EncounterId, TakenAt);
GO

-- Medication list ------------------------------------------------------------------------------
IF OBJECT_ID(N'clinical.Medication', N'U') IS NULL
CREATE TABLE clinical.Medication (
    MedicationId          int IDENTITY(1,1) NOT NULL CONSTRAINT PK_Medication PRIMARY KEY,
    PatientId             int           NOT NULL CONSTRAINT FK_Medication_Patient REFERENCES clinical.Patient (PatientId),
    DrugName              nvarchar(200) NOT NULL,
    DoseAmount            decimal(9,3)  NOT NULL,
    DoseUnit              varchar(10)   NOT NULL,
    Route                 varchar(14)   NOT NULL,
    Frequency             nvarchar(50)  NOT NULL,
    StartDate             date          NULL,
    EndDate               date          NULL,
    Status                varchar(16)   NOT NULL CONSTRAINT DF_Medication_Status DEFAULT 'Active',
    PrescriberStaffUserId int           NULL CONSTRAINT FK_Medication_Prescriber REFERENCES web.StaffUser (id),
    OutsidePrescriber     nvarchar(100) NULL,
    RowVer                rowversion    NOT NULL,
    ModifiedByStaffUserId int           NOT NULL CONSTRAINT FK_Medication_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason          nvarchar(200) NULL,
    ValidFrom             datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo               datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo),
    CONSTRAINT CK_Medication_DrugName CHECK (LEN(DrugName) > 0),
    CONSTRAINT CK_Medication_Dose CHECK (DoseAmount > 0),
    CONSTRAINT CK_Medication_Unit CHECK (DoseUnit IN ('mg', 'mcg', 'g', 'mL', 'units', 'puff', 'tablet', 'capsule', 'drop', 'patch')),
    CONSTRAINT CK_Medication_Route CHECK (Route IN ('Oral', 'Topical', 'Inhaled', 'Subcutaneous', 'Intramuscular', 'Ophthalmic', 'Otic', 'Nasal', 'Transdermal', 'Other')),
    CONSTRAINT CK_Medication_Dates CHECK (EndDate >= StartDate),
    CONSTRAINT CK_Medication_Status CHECK (Status IN ('Active', 'Discontinued', 'EnteredInError')),
    CONSTRAINT CK_Medication_ErrorReason CHECK (Status <> 'EnteredInError' OR LEN(ISNULL(ChangeReason, N'')) > 0)
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.Medication));
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Medication_Patient' AND object_id = OBJECT_ID(N'clinical.Medication'))
    CREATE INDEX IX_Medication_Patient ON clinical.Medication (PatientId, Status);
GO

-- Allergy list ---------------------------------------------------------------------------------
IF OBJECT_ID(N'clinical.Allergy', N'U') IS NULL
CREATE TABLE clinical.Allergy (
    AllergyId             int IDENTITY(1,1) NOT NULL CONSTRAINT PK_Allergy PRIMARY KEY,
    PatientId             int           NOT NULL CONSTRAINT FK_Allergy_Patient REFERENCES clinical.Patient (PatientId),
    Allergen              nvarchar(100) NOT NULL,
    AllergenType          varchar(14)   NOT NULL,
    Reaction              nvarchar(200) NOT NULL,
    Severity              varchar(8)    NOT NULL,
    OnsetDate             date          NULL,
    Status                varchar(16)   NOT NULL CONSTRAINT DF_Allergy_Status DEFAULT 'Active',
    RowVer                rowversion    NOT NULL,
    ModifiedByStaffUserId int           NOT NULL CONSTRAINT FK_Allergy_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason          nvarchar(200) NULL,
    ValidFrom             datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo               datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo),
    CONSTRAINT CK_Allergy_Allergen CHECK (LEN(Allergen) > 0),
    CONSTRAINT CK_Allergy_Type CHECK (AllergenType IN ('Drug', 'Food', 'Environmental', 'Other')),
    CONSTRAINT CK_Allergy_Reaction CHECK (LEN(Reaction) > 0),
    CONSTRAINT CK_Allergy_Severity CHECK (Severity IN ('Mild', 'Moderate', 'Severe')),
    CONSTRAINT CK_Allergy_Status CHECK (Status IN ('Active', 'Inactive', 'EnteredInError')),
    CONSTRAINT CK_Allergy_ErrorReason CHECK (Status <> 'EnteredInError' OR LEN(ISNULL(ChangeReason, N'')) > 0)
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.Allergy));
GO
-- Blocks a duplicate active allergy.
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_Allergy_Active' AND object_id = OBJECT_ID(N'clinical.Allergy'))
    CREATE UNIQUE INDEX UX_Allergy_Active ON clinical.Allergy (PatientId, Allergen) WHERE Status = 'Active';
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Allergy_Patient' AND object_id = OBJECT_ID(N'clinical.Allergy'))
    CREATE INDEX IX_Allergy_Patient ON clinical.Allergy (PatientId, Status);
GO

-- Problem list ---------------------------------------------------------------------------------
IF OBJECT_ID(N'clinical.Problem', N'U') IS NULL
CREATE TABLE clinical.Problem (
    ProblemId             int IDENTITY(1,1) NOT NULL CONSTRAINT PK_Problem PRIMARY KEY,
    PatientId             int           NOT NULL CONSTRAINT FK_Problem_Patient REFERENCES clinical.Patient (PatientId),
    DiagnosisCode         varchar(8)    NOT NULL CONSTRAINT FK_Problem_Code REFERENCES ref.DiagnosisCode (Code),
    Comment               nvarchar(200) NULL,
    OnsetDate             date          NULL,
    ResolvedDate          date          NULL,
    Status                varchar(16)   NOT NULL CONSTRAINT DF_Problem_Status DEFAULT 'Active',
    RowVer                rowversion    NOT NULL,
    ModifiedByStaffUserId int           NOT NULL CONSTRAINT FK_Problem_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason          nvarchar(200) NULL,
    ValidFrom             datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo               datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo),
    CONSTRAINT CK_Problem_Dates CHECK (ResolvedDate >= OnsetDate),
    CONSTRAINT CK_Problem_Status CHECK (Status IN ('Active', 'Resolved', 'EnteredInError')),
    -- Status is Resolved exactly when a resolved date is set (US-19).
    CONSTRAINT CK_Problem_Resolved CHECK (
           (Status =  'Resolved' AND ResolvedDate IS NOT NULL)
        OR (Status <> 'Resolved' AND ResolvedDate IS NULL)),
    CONSTRAINT CK_Problem_ErrorReason CHECK (Status <> 'EnteredInError' OR LEN(ISNULL(ChangeReason, N'')) > 0)
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.Problem));
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Problem_Code' AND object_id = OBJECT_ID(N'clinical.Problem'))
    CREATE INDEX IX_Problem_Code ON clinical.Problem (DiagnosisCode, Status);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Problem_Patient' AND object_id = OBJECT_ID(N'clinical.Problem'))
    CREATE INDEX IX_Problem_Patient ON clinical.Problem (PatientId, Status);
GO

-- "Reviewed with patient" stamps: insert-only ----------------------------------------------------
IF OBJECT_ID(N'clinical.ListReview', N'U') IS NULL
CREATE TABLE clinical.ListReview (
    ReviewId              int IDENTITY(1,1) NOT NULL CONSTRAINT PK_ListReview PRIMARY KEY,
    PatientId             int          NOT NULL CONSTRAINT FK_ListReview_Patient REFERENCES clinical.Patient (PatientId),
    ListType              varchar(10)  NOT NULL,
    EncounterId           int          NULL CONSTRAINT FK_ListReview_Encounter REFERENCES clinical.Encounter (EncounterId),
    ReviewedAtUtc         datetime2(0) NOT NULL CONSTRAINT DF_ListReview_ReviewedAt DEFAULT SYSUTCDATETIME(),
    ReviewedByStaffUserId int          NOT NULL CONSTRAINT FK_ListReview_ReviewedBy REFERENCES web.StaffUser (id),
    CONSTRAINT CK_ListReview_Type CHECK (ListType IN ('Medication', 'Allergy'))
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ListReview_Patient' AND object_id = OBJECT_ID(N'clinical.ListReview'))
    CREATE INDEX IX_ListReview_Patient ON clinical.ListReview (PatientId, ListType, ReviewedAtUtc);
GO

-- Reconciliation flags (US-13) -------------------------------------------------------------------
IF OBJECT_ID(N'clinical.ReconciliationFlag', N'U') IS NULL
CREATE TABLE clinical.ReconciliationFlag (
    FlagId                int IDENTITY(1,1) NOT NULL CONSTRAINT PK_ReconciliationFlag PRIMARY KEY,
    PatientId             int           NOT NULL CONSTRAINT FK_ReconciliationFlag_Patient REFERENCES clinical.Patient (PatientId),
    EncounterId           int           NULL CONSTRAINT FK_ReconciliationFlag_Encounter REFERENCES clinical.Encounter (EncounterId),
    FlagType              varchar(10)   NOT NULL,
    MedicationId          int           NULL CONSTRAINT FK_ReconciliationFlag_Medication REFERENCES clinical.Medication (MedicationId),
    AllergyId             int           NULL CONSTRAINT FK_ReconciliationFlag_Allergy REFERENCES clinical.Allergy (AllergyId),
    Note                  nvarchar(500) NOT NULL,
    RaisedAtUtc           datetime2(0)  NOT NULL CONSTRAINT DF_ReconciliationFlag_RaisedAt DEFAULT SYSUTCDATETIME(),
    RaisedByStaffUserId   int           NOT NULL CONSTRAINT FK_ReconciliationFlag_RaisedBy REFERENCES web.StaffUser (id),
    ResolvedAtUtc         datetime2(0)  NULL,
    ResolvedByStaffUserId int           NULL CONSTRAINT FK_ReconciliationFlag_ResolvedBy REFERENCES web.StaffUser (id),
    ResolutionNote        nvarchar(500) NULL,
    ModifiedByStaffUserId int           NOT NULL CONSTRAINT FK_ReconciliationFlag_ModifiedBy REFERENCES web.StaffUser (id),
    ChangeReason          nvarchar(200) NULL,
    ValidFrom             datetime2(3) GENERATED ALWAYS AS ROW START HIDDEN NOT NULL,
    ValidTo               datetime2(3) GENERATED ALWAYS AS ROW END HIDDEN NOT NULL,
    PERIOD FOR SYSTEM_TIME (ValidFrom, ValidTo),
    CONSTRAINT CK_ReconciliationFlag_Type CHECK (FlagType IN ('Medication', 'Allergy')),
    -- A linked entry must match the flag type. Both empty means a newly reported item.
    CONSTRAINT CK_ReconciliationFlag_Link CHECK (
        (MedicationId IS NULL OR FlagType = 'Medication') AND (AllergyId IS NULL OR FlagType = 'Allergy')),
    CONSTRAINT CK_ReconciliationFlag_Resolution CHECK (
           (ResolvedAtUtc IS NULL AND ResolvedByStaffUserId IS NULL)
        OR (ResolvedAtUtc IS NOT NULL AND ResolvedByStaffUserId IS NOT NULL))
) WITH (SYSTEM_VERSIONING = ON (HISTORY_TABLE = history.ReconciliationFlag));
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_ReconciliationFlag_Patient' AND object_id = OBJECT_ID(N'clinical.ReconciliationFlag'))
    CREATE INDEX IX_ReconciliationFlag_Patient ON clinical.ReconciliationFlag (PatientId, ResolvedAtUtc);
GO

-- Amendments requested by patients: insert-only (45 CFR 164.526) ---------------------------------
IF OBJECT_ID(N'clinical.Amendment', N'U') IS NULL
CREATE TABLE clinical.Amendment (
    AmendmentId           int IDENTITY(1,1) NOT NULL CONSTRAINT PK_Amendment PRIMARY KEY,
    PatientId             int            NOT NULL CONSTRAINT FK_Amendment_Patient REFERENCES clinical.Patient (PatientId),
    EncounterId           int            NULL CONSTRAINT FK_Amendment_Encounter REFERENCES clinical.Encounter (EncounterId),
    RequestedOn           date           NOT NULL,
    RequestedBy           nvarchar(100)  NOT NULL,
    TargetDescription     nvarchar(200)  NOT NULL,
    AmendmentText         nvarchar(2000) NOT NULL,
    Decision              varchar(8)     NOT NULL,
    DenialReason          nvarchar(500)  NULL,
    RecordedAtUtc         datetime2(0)   NOT NULL CONSTRAINT DF_Amendment_RecordedAt DEFAULT SYSUTCDATETIME(),
    RecordedByStaffUserId int            NOT NULL CONSTRAINT FK_Amendment_RecordedBy REFERENCES web.StaffUser (id),
    CONSTRAINT CK_Amendment_Decision CHECK (Decision IN ('Accepted', 'Denied')),
    CONSTRAINT CK_Amendment_DenialReason CHECK (Decision <> 'Denied' OR LEN(ISNULL(DenialReason, N'')) > 0)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_Amendment_Patient' AND object_id = OBJECT_ID(N'clinical.Amendment'))
    CREATE INDEX IX_Amendment_Patient ON clinical.Amendment (PatientId);
GO
