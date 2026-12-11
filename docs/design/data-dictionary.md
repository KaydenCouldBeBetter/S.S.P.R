# Data dictionary

Exported from database design v1. Table and column names were compared with the live `db_lab2`
catalog on Dec 9, 2026: 19 tables, no differences. Types, constraints and notes were not compared.
Diagram: [erd.png](erd.png).

Every application table, column by column, with its PHI classification. Times are stored in UTC; dates without a time are calendar dates.

**PHI column key**

| Mark   | Meaning                                                                                                                                                                                                  |
|--------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| ID     | One of HIPAA's 18 identifiers (45 CFR 164.514(b)(2)): names, address parts smaller than a state, dates tied to the person (birth, visit, onset), phone, medical record number, health plan member number |
| Health | Health information: becomes PHI because the row links to a patient                                                                                                                                       |
| —      | Not PHI: staff data, codes, internal keys, settings                                                                                                                                                      |

Internal keys such as PatientId are marked — because the number means nothing outside the database, but any row that carries one is PHI as a whole and is protected like the rest.

**Versioning columns.** Every temporal table (marked T below) also has these four columns. They aren't repeated in each table.

| Column                | Type          | Null | Constraint                                               | PHI    | Notes                                                    |
|-----------------------|---------------|------|----------------------------------------------------------|--------|----------------------------------------------------------|
| ModifiedByStaffUserId | int           | No   | FK → web.StaffUser                                       | —      | Set by every insert and update procedure                 |
| ChangeReason          | nvarchar(200) | Yes  | Required by procedure for medication and allergy changes | Health | Staff-typed; may mention clinical facts                  |
| ValidFrom             | datetime2(3)  | No   | GENERATED ALWAYS AS ROW START, HIDDEN                    | —      | Set by the engine                                        |
| ValidTo               | datetime2(3)  | No   | GENERATED ALWAYS AS ROW END, HIDDEN                      | —      | Set by the engine; history rows go to the history schema |

**Row version.** Patient, EncounterNote, Medication, Allergy, and Problem also have RowVer (rowversion, not null, set by the engine, not PHI), used to reject stale saves (D9).

## Accounts

### web.StaffUser

Django custom user model (extends AbstractUser, with the inherited email column removed), created by Django migrations. Column names that Django inherits stay lowercase; added fields use db_column to match the T-SQL naming. Staff data only, no PHI.

| Column                  | Type          | Null     | Constraint                                                                                                   | PHI | Notes                                                         |
|-------------------------|---------------|----------|--------------------------------------------------------------------------------------------------------------|-----|---------------------------------------------------------------|
| id                      | int identity  | No       | PK                                                                                                           | —   | Referenced by every \*StaffUserId column                      |
| username                | nvarchar(150) | No       | UNIQUE                                                                                                       | —   | One per person; no shared accounts (NFR-01)                   |
| password                | nvarchar(128) | No       |                                                                                                              | —   | Salted PBKDF2 hash (Django default); never plaintext          |
| first_name, last_name   | nvarchar(150) | No       |                                                                                                              | —   | Shown on notes and audit reports                              |
| RoleCode                | varchar(20)   | No       | CHECK IN ('Provider', 'Nurse', 'MedicalAssistant', 'FrontDesk', 'Billing', 'PracticeManager', 'SystemAdmin') | —   | Exactly one role (US-01); picks the database connection       |
| Credentials             | varchar(10)   | Yes      |                                                                                                              | —   | MD, DO, NP, RN, CMA                                           |
| is_active               | bit           | No       | DEFAULT 1                                                                                                    | —   | 0 = disabled; blocks sign-in and every procedure call (US-02) |
| DisabledAt              | datetime2(0)  | Yes      |                                                                                                              | —   |                                                               |
| DisabledByStaffUserId   | int           | Yes      | FK → web.StaffUser                                                                                           | —   |                                                               |
| MustChangePassword      | bit           | No       | DEFAULT 0                                                                                                    | —   | Set by an admin reset (US-05)                                 |
| TemporaryPasswordIssuedAt | datetime2(0)  | Yes      |                                                                                                               | —   | Set by an admin reset; password expires 24 h later (US-05)|
| is_staff, is_superuser  | bit           | No       | Always 0                                                                                                     | —   | Inherited; Django admin is not installed                      |
| last_login, date_joined | datetimeoffset | Yes / No |                                                                                                              | —   | Inherited                                                     |

The allauth MFA table (web.mfa_authenticator) holds each user's TOTP secret and recovery codes, encrypted by the app before they're stored. Django's session and django-axes lockout tables also sit in web; they hold no patient data.

## Patient and insurance

### clinical.Patient (T)

| Column         | Type          | Null | Constraint                                     | PHI    | Notes                                                |
|----------------|---------------|------|------------------------------------------------|--------|------------------------------------------------------|
| PatientId      | int identity  | No   | PK                                             | —      | Internal key                                         |
| MRN            | varchar(12)   | No   | UNIQUE; DEFAULT from sequence clinical.seq_MRN | ID     | Medical record number, e.g. HP0004127                |
| FirstName      | nvarchar(50)  | No   |                                                | ID     |                                                      |
| MiddleName     | nvarchar(50)  | Yes  |                                                | ID     |                                                      |
| LastName       | nvarchar(60)  | No   |                                                | ID     |                                                      |
| DateOfBirth    | date          | No   | CHECK between 1900-01-01 and today             | ID     |                                                      |
| SexAtBirth     | char(1)       | No   | CHECK IN ('F', 'M', 'X', 'U')                  | Health |                                                      |
| AddressLine1   | nvarchar(100) | No   |                                                | ID     |                                                      |
| AddressLine2   | nvarchar(100) | Yes  |                                                | ID     |                                                      |
| City           | nvarchar(60)  | No   |                                                | ID     | Kept with ZIP on purpose (see Design: Normalization) |
| StateCode      | char(2)       | No   | CHECK LIKE '\[A-Z\]\[A-Z\]'                    | —      | State alone is not an identifier                     |
| PostalCode     | varchar(10)   | No   | CHECK 5-digit or ZIP+4 pattern                 | ID     |                                                      |
| Phone          | varchar(10)   | No   | CHECK 10 digits only                           | ID     | Stored without punctuation; formatted on screen      |
| IsActive       | bit           | No   | DEFAULT 1                                      | —      | Inactive instead of deleted                          |
| InactiveReason | nvarchar(200) | Yes  |                                                | Health | e.g. moved away, deceased                            |

Indexes: (LastName, FirstName, DateOfBirth) for search (US-07); DateOfBirth and Phone for the duplicate check (US-08). No Social Security number or email address is stored.

### clinical.PatientInsurance (T)

| Column                 | Type         | Null | Constraint                                    | PHI | Notes                                         |
|------------------------|--------------|------|-----------------------------------------------|-----|-----------------------------------------------|
| InsuranceId            | int identity | No   | PK                                            | —   |                                               |
| PatientId              | int          | No   | FK → Patient                                  | —   |                                               |
| PayerId                | int          | No   | FK → ref.Payer                                | —   |                                               |
| MemberId               | varchar(30)  | No   |                                               | ID  | Health plan beneficiary number                |
| GroupNumber            | varchar(30)  | Yes  |                                               | —   | Identifies the employer group, not the person |
| SubscriberRelationship | varchar(10)  | No   | CHECK IN ('Self', 'Spouse', 'Child', 'Other') | —   |                                               |
| CoverageRank           | tinyint      | No   | CHECK IN (1, 2)                               | —   | 1 = primary, 2 = secondary                    |
| EffectiveDate          | date         | No   |                                               | ID  |                                               |
| EndDate                | date         | Yes  | CHECK EndDate \>= EffectiveDate               | ID  |                                               |
| IsActive               | bit          | No   | DEFAULT 1                                     | —   |                                               |

Unique filtered index on (PatientId, CoverageRank) WHERE IsActive = 1, so a patient can't have two active primary plans.

## Encounters

### clinical.Encounter (T)

| Column                 | Type           | Null | Constraint                                                            | PHI    | Notes                                                   |
|------------------------|----------------|------|-----------------------------------------------------------------------|--------|---------------------------------------------------------|
| EncounterId            | int identity   | No   | PK                                                                    | —      |                                                         |
| PatientId              | int            | No   | FK → Patient                                                          | —      |                                                         |
| ProviderStaffUserId    | int            | No   | FK → web.StaffUser                                                    | —      | Check-in procedure confirms the user's role is Provider |
| CheckInAt              | datetime2(0)   | No   | DEFAULT SYSUTCDATETIME()                                              | ID     | Date of service                                         |
| CheckedInByStaffUserId | int            | No   | FK → web.StaffUser                                                    | —      |                                                         |
| Status                 | varchar(12)    | No   | CHECK IN ('CheckedIn', 'Roomed', 'InProgress', 'Signed', 'Cancelled') | —      |                                                         |
| ChiefComplaint         | nvarchar(500)  | Yes  |                                                                       | Health | US-12                                                   |
| IntakeNotes            | nvarchar(2000) | Yes  |                                                                       | Health | US-12                                                   |
| SignedAt               | datetime2(0)   | Yes  |                                                                       | ID     |                                                         |
| SignedByStaffUserId    | int            | Yes  | FK → web.StaffUser                                                    | —      |                                                         |

Table CHECK: Status = 'Signed' exactly when SignedAt and SignedByStaffUserId are both set. Indexes: (PatientId, CheckInAt), (ProviderStaffUserId, CheckInAt) for RPT-5, (Status, CheckInAt) for the worklist. New-versus-established is computed in RPT-5 from the patient's earlier encounters, not stored.

### clinical.EncounterNote (T)

One row per encounter, kept apart from Encounter because Front Desk and Billing may read the encounter header but never the note.

| Column      | Type          | Null | Constraint         | PHI    | Notes                               |
|-------------|---------------|------|--------------------|--------|-------------------------------------|
| EncounterId | int           | No   | PK; FK → Encounter | —      | 1 : 1                               |
| NoteText    | nvarchar(max) | Yes  |                    | Health | Null while drafting                 |
| Assessment  | nvarchar(max) | Yes  |                    | Health |                                     |
| PlanText    | nvarchar(max) | Yes  |                    | Health | Shown to the MA in the rooming view |

The save procedure refuses any change once the encounter is Signed (US-17).

### clinical.EncounterAddendum (insert-only)

| Column               | Type           | Null | Constraint               | PHI    | Notes                    |
|----------------------|----------------|------|--------------------------|--------|--------------------------|
| AddendumId           | int identity   | No   | PK                       | —      |                          |
| EncounterId          | int            | No   | FK → Encounter           | —      | Encounter must be Signed |
| AddendumText         | nvarchar(4000) | No   | CHECK LEN \> 0           | Health |                          |
| CreatedAtUtc         | datetime2(0)   | No   | DEFAULT SYSUTCDATETIME() | ID     |                          |
| CreatedByStaffUserId | int            | No   | FK → web.StaffUser       | —      |                          |

### clinical.EncounterDiagnosis (T)

| Column        | Type       | Null | Constraint                                             | PHI    | Notes                 |
|---------------|------------|------|--------------------------------------------------------|--------|-----------------------|
| EncounterId   | int        | No   | PK (part 1); FK → Encounter                            | —      |                       |
| DiagnosisCode | varchar(8) | No   | PK (part 2); FK → ref.DiagnosisCode                    | Health |                       |
| Sequence      | tinyint    | No   | CHECK BETWEEN 1 AND 12; unique per encounter among Active rows | —      | 1 = primary diagnosis |
| Status        | varchar(16) | No  | DEFAULT 'Active'; CHECK IN ('Active', 'EnteredInError') | Health | ChangeReason required to mark an error (D6) |

Codes stay editable after signing so billing gaps can be fixed (RPT-4), by any provider (D8); every change is versioned. Re-adding a code marked in error reactivates its row.

### clinical.Vitals (T)

| Column             | Type         | Null | Constraint                   | PHI    | Notes                                              |
|--------------------|--------------|------|------------------------------|--------|----------------------------------------------------|
| VitalsId           | int identity | No   | PK                           | —      | More than one set per visit is allowed (repeat BP) |
| EncounterId        | int          | No   | FK → Encounter               | —      |                                                    |
| TakenAt            | datetime2(0) | No   | DEFAULT SYSUTCDATETIME()     | ID     |                                                    |
| SystolicMmHg       | smallint     | Yes  | CHECK BETWEEN 50 AND 300     | Health |                                                    |
| DiastolicMmHg      | smallint     | Yes  | CHECK BETWEEN 20 AND 200     | Health |                                                    |
| PulseBpm           | smallint     | Yes  | CHECK BETWEEN 20 AND 250     | Health |                                                    |
| TempF              | decimal(4,1) | Yes  | CHECK BETWEEN 90.0 AND 110.0 | Health |                                                    |
| WeightLb           | decimal(5,1) | Yes  | CHECK BETWEEN 1.0 AND 1000.0 | Health |                                                    |
| HeightIn           | decimal(4,1) | Yes  | CHECK BETWEEN 10.0 AND 96.0  | Health |                                                    |
| SpO2Pct            | tinyint      | Yes  | CHECK BETWEEN 50 AND 100     | Health |                                                    |
| RespRatePerMin     | tinyint      | Yes  | CHECK BETWEEN 4 AND 60       | Health | Added by 14_clinical_vitals_detail.sql             |
| PainScore          | tinyint      | Yes  | CHECK BETWEEN 0 AND 10       | Health | 0 is a real score                                  |
| Position           | varchar(8)   | Yes  | CHECK IN ('Sitting', 'Standing', 'Lying') | Health | Describes a measurement; never enough alone |
| VitalsNote         | nvarchar(200) | Yes | CHECK LEN > 0                | Health | Free text; describes a measurement                 |
| TakenByStaffUserId | int          | No   | FK → web.StaffUser           | —      |                                                    |
| Status             | varchar(16)  | No   | DEFAULT 'Active'; CHECK IN ('Active', 'EnteredInError') | Health | ChangeReason required to mark an error (D6) |

Table CHECKs: systolic and diastolic are both set or both null, and systolic is greater than diastolic; at least one measurement is present (`CK_Vitals_AnyMeasurement`: BP, pulse, temperature, weight, height, SpO₂, respiratory rate or pain; position and the note don't count). These reject impossible values; the out-of-range warnings in US-11 (for example, BP at or above 180/120) are shown by the app and don't block saving. BMI is computed, not stored.

## Clinical lists

### clinical.Medication (T)

| Column                | Type          | Null | Constraint                                                                                                                      | PHI    | Notes                                        |
|-----------------------|---------------|------|---------------------------------------------------------------------------------------------------------------------------------|--------|----------------------------------------------|
| MedicationId          | int identity  | No   | PK                                                                                                                              | —      |                                              |
| PatientId             | int           | No   | FK → Patient                                                                                                                    | —      |                                              |
| DrugName              | nvarchar(200) | No   |                                                                                                                                 | Health | Free text; no drug database in scope         |
| DoseAmount            | decimal(9,3)  | No   | CHECK \> 0                                                                                                                      | Health | Dose history = this column over time (US-18) |
| DoseUnit              | varchar(10)   | No   | CHECK IN ('mg', 'mcg', 'g', 'mL', 'units', 'puff', 'tablet', 'capsule', 'drop', 'patch')                                        | Health |                                              |
| Route                 | varchar(14)   | No   | CHECK IN ('Oral', 'Topical', 'Inhaled', 'Subcutaneous', 'Intramuscular', 'Ophthalmic', 'Otic', 'Nasal', 'Transdermal', 'Other') | Health |                                              |
| Frequency             | nvarchar(50)  | No   |                                                                                                                                 | Health | e.g. twice daily                             |
| StartDate             | date          | Yes  |                                                                                                                                 | ID     |                                              |
| EndDate               | date          | Yes  | CHECK EndDate \>= StartDate                                                                                                     | ID     |                                              |
| Status                | varchar(16)   | No   | CHECK IN ('Active', 'Discontinued', 'EnteredInError')                                                                           | Health |                                              |
| PrescriberStaffUserId | int           | Yes  | FK → web.StaffUser                                                                                                              | —      | Null when prescribed outside the practice    |
| OutsidePrescriber     | nvarchar(100) | Yes  |                                                                                                                                 | —      | Clinician name, not the patient's            |

Index: (PatientId, Status).

### clinical.Allergy (T)

| Column       | Type          | Null | Constraint                                          | PHI    | Notes            |
|--------------|---------------|------|-----------------------------------------------------|--------|------------------|
| AllergyId    | int identity  | No   | PK                                                  | —      |                  |
| PatientId    | int           | No   | FK → Patient                                        | —      |                  |
| Allergen     | nvarchar(100) | No   |                                                     | Health |                  |
| AllergenType | varchar(14)   | No   | CHECK IN ('Drug', 'Food', 'Environmental', 'Other') | Health |                  |
| Reaction     | nvarchar(200) | No   |                                                     | Health | Required (US-15) |
| Severity     | varchar(8)    | No   | CHECK IN ('Mild', 'Moderate', 'Severe')             | Health | Required (US-15) |
| OnsetDate    | date          | Yes  |                                                     | ID     |                  |
| Status       | varchar(16)   | No   | CHECK IN ('Active', 'Inactive', 'EnteredInError')   | Health |                  |

Unique filtered index on (PatientId, Allergen) WHERE Status = 'Active' blocks a duplicate active allergy.

### clinical.Problem (T)

| Column        | Type          | Null | Constraint                                        | PHI    | Notes                                       |
|---------------|---------------|------|---------------------------------------------------|--------|---------------------------------------------|
| ProblemId     | int identity  | No   | PK                                                | —      |                                             |
| PatientId     | int           | No   | FK → Patient                                      | —      |                                             |
| DiagnosisCode | varchar(8)    | No   | FK → ref.DiagnosisCode                            | Health | Description comes from the code table (3NF) |
| Comment       | nvarchar(200) | Yes  |                                                   | Health |                                             |
| OnsetDate     | date          | Yes  |                                                   | ID     |                                             |
| ResolvedDate  | date          | Yes  | CHECK ResolvedDate \>= OnsetDate                  | ID     |                                             |
| Status        | varchar(16)   | No   | CHECK IN ('Active', 'Resolved', 'EnteredInError') | Health |                                             |

Table CHECK: Status = 'Resolved' exactly when ResolvedDate is set (US-19). Index: (DiagnosisCode, Status) for RPT-1 and RPT-2.

### clinical.ListReview (insert-only)

| Column                | Type         | Null | Constraint                         | PHI | Notes                                     |
|-----------------------|--------------|------|------------------------------------|-----|-------------------------------------------|
| ReviewId              | int identity | No   | PK                                 | —   |                                           |
| PatientId             | int          | No   | FK → Patient                       | —   |                                           |
| ListType              | varchar(10)  | No   | CHECK IN ('Medication', 'Allergy') | —   |                                           |
| EncounterId           | int          | Yes  | FK → Encounter                     | —   |                                           |
| ReviewedAtUtc         | datetime2(0) | No   | DEFAULT SYSUTCDATETIME()           | ID  | The "reviewed with patient" stamp (US-14) |
| ReviewedByStaffUserId | int          | No   | FK → web.StaffUser                 | —   |                                           |

An empty allergy list plus a review stamp displays as "No known allergies, reviewed (date) by (nurse)", so no separate flag column is needed.

### clinical.ReconciliationFlag (T)

| Column                | Type          | Null | Constraint                         | PHI    | Notes                                 |
|-----------------------|---------------|------|------------------------------------|--------|---------------------------------------|
| FlagId                | int identity  | No   | PK                                 | —      |                                       |
| PatientId             | int           | No   | FK → Patient                       | —      |                                       |
| EncounterId           | int           | Yes  | FK → Encounter                     | —      |                                       |
| FlagType              | varchar(10)   | No   | CHECK IN ('Medication', 'Allergy') | —      |                                       |
| MedicationId          | int           | Yes  | FK → Medication                    | —      | Set only when FlagType = 'Medication' |
| AllergyId             | int           | Yes  | FK → Allergy                       | —      | Set only when FlagType = 'Allergy'    |
| Note                  | nvarchar(500) | No   |                                    | Health | What the patient reported (US-13)     |
| RaisedAtUtc           | datetime2(0)  | No   | DEFAULT SYSUTCDATETIME()           | ID     |                                       |
| RaisedByStaffUserId   | int           | No   | FK → web.StaffUser                 | —      |                                       |
| ResolvedAtUtc         | datetime2(0)  | Yes  |                                    | ID     |                                       |
| ResolvedByStaffUserId | int           | Yes  | FK → web.StaffUser                 | —      |                                       |
| ResolutionNote        | nvarchar(500) | Yes  |                                    | Health |                                       |

Table CHECKs: the linked ID matches FlagType (both null means a newly reported item); ResolvedAtUtc and ResolvedByStaffUserId are both set or both null.

### clinical.Amendment (insert-only)

| Column                | Type           | Null | Constraint                              | PHI    | Notes                               |
|-----------------------|----------------|------|-----------------------------------------|--------|-------------------------------------|
| AmendmentId           | int identity   | No   | PK                                      | —      |                                     |
| PatientId             | int            | No   | FK → Patient                            | —      |                                     |
| EncounterId           | int            | Yes  | FK → Encounter                          | —      |                                     |
| RequestedOn           | date           | No   |                                         | ID     | Starts the response clock (164.526) |
| RequestedBy           | nvarchar(100)  | No   |                                         | ID     | Patient or personal representative  |
| TargetDescription     | nvarchar(200)  | No   |                                         | Health | Which entry the request concerns    |
| AmendmentText         | nvarchar(2000) | No   |                                         | Health |                                     |
| Decision              | varchar(8)     | No   | CHECK IN ('Accepted', 'Denied')         | —      |                                     |
| DenialReason          | nvarchar(500)  | Yes  | CHECK required when Decision = 'Denied' | Health |                                     |
| RecordedAtUtc         | datetime2(0)   | No   | DEFAULT SYSUTCDATETIME()                | ID     |                                     |
| RecordedByStaffUserId | int            | No   | FK → web.StaffUser                      | —      |                                     |

The original entry is never overwritten: its earlier version stays in the history table, and this row is shown beside it (US-21).

## Audit

### audit.AuditEvent (append-only ledger)

Created WITH (LEDGER = ON (APPEND_ONLY = ON)). The engine adds two hidden columns (ledger_start_transaction_id, ledger_start_sequence_number) and rejects UPDATE and DELETE from every principal.

| Column        | Type            | Null | Constraint                                                                                                                                                                                                                                                       | PHI    | Notes                                                                                                                                |
|---------------|-----------------|------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------|--------------------------------------------------------------------------------------------------------------------------------------|
| AuditEventId  | bigint identity | No   | PK                                                                                                                                                                                                                                                               | —      |                                                                                                                                      |
| OccurredAtUtc | datetime2(3)    | No   | DEFAULT SYSUTCDATETIME()                                                                                                                                                                                                                                         | ID     | When linked to a patient, the time of a chart access                                                                                 |
| StaffUserId   | int             | Yes  | No FK, by design                                                                                                                                                                                                                                                 | —      | Null when a failed sign-in names no real user                                                                                        |
| Username      | nvarchar(150)   | Yes  |                                                                                                                                                                                                                                                                  | —      | Snapshot at event time; also the attempted name on failures                                                                          |
| RoleCode      | varchar(20)     | Yes  |                                                                                                                                                                                                                                                                  | —      | Snapshot at event time                                                                                                               |
| EventType     | varchar(24)     | No   | CHECK IN ('SignIn', 'SignInFailed', 'Lockout', 'SignOut', 'MfaEnrolled', 'AccountCreated', 'AccountDisabled', 'AccountChanged', 'PasswordReset', 'Search', 'View', 'Create', 'Update', 'ReportRun', 'Export', 'BreakGlass', 'DuplicateOverride', 'EncounterTakeover', 'AccessDenied') | —      |                                                                                                                                      |
| PatientId     | int             | Yes  | No FK, by design                                                                                                                                                                                                                                                 | —      | Null for sign-in, account, and aggregate-report events                                                                               |
| ObjectType    | varchar(30)     | Yes  |                                                                                                                                                                                                                                                                  | —      | e.g. Medication, Encounter, RPT-6                                                                                                    |
| ObjectId      | bigint          | Yes  |                                                                                                                                                                                                                                                                  | —      |                                                                                                                                      |
| Outcome       | varchar(8)      | No   | CHECK IN ('Success', 'Denied', 'Failure')                                                                                                                                                                                                                        | —      |                                                                                                                                      |
| Detail        | nvarchar(400)   | Yes  |                                                                                                                                                                                                                                                                  | Health | Only staff-typed reasons (break-glass, duplicate override) and non-identifying report filters; never search terms or clinical values |
| ClientIp      | varchar(45)     | Yes  |                                                                                                                                                                                                                                                                  | —      | Staff workstation address (IPv4 or IPv6)                                                                                             |

Indexes: (PatientId, OccurredAtUtc) for RPT-6; (StaffUserId, OccurredAtUtc) for RPT-7; (EventType, OccurredAtUtc) for RPT-8.

### audit.BreakGlassAccess (append-only ledger)

| Column       | Type            | Null | Constraint                         | PHI    | Notes                                                  |
|--------------|-----------------|------|------------------------------------|--------|--------------------------------------------------------|
| BreakGlassId | bigint identity | No   | PK                                 | —      |                                                        |
| StaffUserId  | int             | No   | No FK, by design                   | —      | Nurse or Medical Assistant                             |
| PatientId    | int             | No   | No FK, by design                   | —      |                                                        |
| Reason       | nvarchar(400)   | No   | CHECK LEN(Reason) \>= 10           | Health | Typed by the user (US-20)                              |
| StartedAtUtc | datetime2(0)    | No   | DEFAULT SYSUTCDATETIME()           | ID     |                                                        |
| ExpiresAtUtc | datetime2(0)    | No   | CHECK ExpiresAtUtc \> StartedAtUtc | ID     | Start + 4 hours; the app also ends it with the session |

Index: (StaffUserId, PatientId, ExpiresAtUtc), which the read procedures use to check for an active grant.

## Reference and settings

### ref.DiagnosisCode

| Column      | Type          | Null | Constraint                       | PHI | Notes                                                       |
|-------------|---------------|------|----------------------------------|-----|-------------------------------------------------------------|
| Code        | varchar(8)    | No   | PK; CHECK LIKE '\[A-Z\]\[0-9\]%' | —   | ICD-10-CM, e.g. I10, E11.9                                  |
| Description | nvarchar(250) | No   |                                  | —   |                                                             |
| Category    | varchar(30)   | Yes  |                                  | —   | e.g. Hypertension, Diabetes; drives RPT-1 and RPT-2 filters |
| IsChronic   | bit           | No   | DEFAULT 0                        | —   | RPT-1 follow-up list                                        |
| IsActive    | bit           | No   | DEFAULT 1                        | —   |                                                             |

Seeded with about 40 common primary-care codes. ICD-10-CM is published by CDC and CMS for public use.

### ref.Payer

| Column    | Type          | Null | Constraint                                                          | PHI | Notes                             |
|-----------|---------------|------|---------------------------------------------------------------------|-----|-----------------------------------|
| PayerId   | int identity  | No   | PK                                                                  | —   |                                   |
| PayerName | nvarchar(100) | No   | UNIQUE                                                              | —   | Fictional plan names in seed data |
| PayerType | varchar(12)   | No   | CHECK IN ('Commercial', 'Medicare', 'Medicaid', 'SelfPay', 'Other') | —   |                                   |

### app.PracticeSetting (T)

| Column       | Type          | Null | Constraint | PHI | Notes |
|--------------|---------------|------|------------|-----|-------|
| SettingKey   | varchar(50)   | No   | PK         | —   |       |
| SettingValue | nvarchar(400) | No   |            | —   |       |
| Description  | nvarchar(200) | Yes  |            | —   |       |

Seeded keys: PracticeName, TimeZone (Eastern Standard Time), OfficeOpen (08:00), OfficeClose (17:00), BpGoalSystolic (140), BpGoalDiastolic (90), FollowUpMonths (6). Changes are versioned and audited (US-30).
