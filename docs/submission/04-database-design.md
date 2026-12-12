# 4. Database Design

DB Lab 2: Secure Patient Records System for Primary Care  
Kayden Streiff · CISY 8503 · Prof. Evan Enke · December 11, 2026

This document describes the database: its tables, how history and audit work, how roles map to database
permissions, and how the scripts build it. The full column list is the
[data dictionary](../design/data-dictionary.md). All data is synthetic.

## 4.1 At a glance

The database `db_lab2` holds **19 tables in five schemas**, plus two schemas that hold only stored
procedures. Staff reach patient data only through procedures.

| Schema | Contents | Direct table access at runtime |
|---|---|---|
| `web` | `StaffUser` and Django's session, authenticator and lockout tables | `web_app` only: sign-in machinery, never clinical data |
| `clinical` | 13 tables: Patient, PatientInsurance, Encounter, EncounterNote, EncounterAddendum, EncounterDiagnosis, Vitals, Medication, Allergy, Problem, ListReview, ReconciliationFlag, Amendment | None |
| `audit` | `AuditEvent`, `BreakGlassAccess` (append-only ledger tables) | None |
| `ref` | `DiagnosisCode`, `Payer` | None |
| `app` | `PracticeSetting` | None |
| `api`, `rpt` | No tables: 48 `api` procedures and 9 `rpt` report procedures | `EXECUTE`, granted per role |

Four mechanisms carry most of the HIPAA safeguards:

1. **No direct table access.** Every schema is owned by `dbo`, so ownership chaining lets a procedure read its
   tables while the caller holds no table permission (164.312(a)(1)).
2. **One database role per clinical role.** The access matrix is a set of `GRANT` statements the engine
   enforces, so a missed check in the application cannot expose data to the wrong role (164.308(a)(4),
   164.502(b)).
3. **Temporal tables and no deletes.** The engine keeps every version of every clinical row. No role,
   System Admin included, can delete outside the `web` schema (164.312(c)).
4. **An append-only ledger for audit.** The engine accepts only `INSERT` on `AuditEvent`, even from `dbo`, and
   a hash chain shows tampering (164.312(b)).

Identifiers are kept to what the workflows use: name, birth date, sex, address, phone and insurance member
ID. No Social Security number or email address is collected, because no story needs them (decision D4).

## 4.2 Entity-relationship diagram

![Entity-relationship diagram, 19 tables](../design/erd.png)

Patient anchors all 13 clinical tables, directly or through Encounter. The audit tables stand alone by design. Every temporal table also points to `StaffUser` through `ModifiedByStaffUserId`. That link is left off the
drawing to keep it readable.

## 4.3 Normalization

Every table is in third normal form except for three exceptions I made on purpose.

| Form | How the schema meets it | Example |
|---|---|---|
| 1NF | Anything that can occur more than once per parent gets its own table | Diagnosis codes go in `EncounterDiagnosis`, not `Dx1`, `Dx2`, `Dx3`; insurance plans go in `PatientInsurance` |
| 2NF | The only composite key is `EncounterDiagnosis (EncounterId, DiagnosisCode)`; `Sequence` depends on both | A code's description depends on the code alone, so it lives in `ref.DiagnosisCode` |
| 3NF | Facts that depend on a non-key column move out; computed values are not stored | Payer name is in `ref.Payer`; age, BMI and new-versus-established are computed in queries |

| Exception | What looks redundant | Why it stays |
|---|---|---|
| Patient address | City and State stored beside PostalCode | A ZIP code does not strictly determine the city, and a lookup table would need a data feed for no workflow benefit |
| `AuditEvent` | `RoleCode` and `Username` copied onto each row | They record the role and name at the moment of the event; the trail must still say what they were after a role change |
| `AuditEvent`, `BreakGlassAccess` | `PatientId` and `StaffUserId` have no foreign key | An audit insert must never fail or block because of another table's state; the procedures that write these rows validate the IDs first |

`Encounter` has both `Status` and `SignedAt`. A `CHECK` constraint ties them together: the status is Signed
exactly when `SignedAt` is set.

## 4.4 History design

Eleven tables are **system-versioned temporal tables**: ten in `clinical` and `PracticeSetting` in `app`. The
engine copies the old row to a history table on every `UPDATE`, stamped with the time range it was current, and
the application cannot skip it.

| Table | Why its history matters | Story |
|---|---|---|
| Patient, PatientInsurance | Contact, name and coverage at the date of a visit | US-09 |
| Encounter | Status from check-in to signing | US-10, US-17 |
| EncounterNote | Drafts before signing; proof a signed note did not change | US-17 |
| EncounterDiagnosis | Codes added or marked in error after signing | US-23 |
| Vitals | Corrected readings | US-11 |
| Medication, Allergy | Full dose and reconciliation history | US-14, US-18 |
| Problem | Onset and resolved dates | US-19 |
| ReconciliationFlag | Raised and resolved flags | US-13 |
| PracticeSetting | Who changed a setting and when | US-30 |

**Who and why.** A temporal table records when a row changed, not who changed it. Each versioned table also
carries `ModifiedByStaffUserId` and `ChangeReason`, which every update procedure sets. The medication and
allergy procedures reject a change that has no reason.

**Nothing is deleted.** A wrong or finished entry changes status instead: Medication to Discontinued, Problem
to Resolved, Allergy to Inactive, and any of them, a diagnosis code or a set of vitals to EnteredInError.
An entry in error needs a reason, shows struck through under "Corrections", and drops out of active lists,
the summary and reports.

**Stale saves are refused.** Patient, EncounterNote, Medication, Allergy and Problem each carry a
`rowversion` column. The update procedure takes the value the user read and refuses the save if the row has
changed since.

**Insert-only tables.** `EncounterAddendum`, `ListReview` and `Amendment` never change once written. A
signed note is corrected by an addendum, and a patient's requested correction is a linked `Amendment` row
(US-17, US-21; 164.526).

The dose history for US-18 is one query:

```sql
SELECT m.DoseAmount, m.DoseUnit, m.Frequency, m.Status, m.ChangeReason,
       u.FirstName + ' ' + u.LastName AS ChangedBy, m.ValidFrom AS ChangedAtUtc
FROM clinical.Medication FOR SYSTEM_TIME ALL AS m
JOIN web.StaffUser AS u ON u.Id = m.ModifiedByStaffUserId
WHERE m.MedicationId = @MedicationId
ORDER BY m.ValidFrom;
```

## 4.5 Audit design

```mermaid
flowchart LR
  subgraph W["Writers (procedures only)"]
    A1["api procedures<br/>view, create, update, denial"]
    A2["rpt procedures<br/>report run, export"]
    A3["audit.usp_LogSecurityEvent<br/>sign-in, lockout, account change"]
    A4["api.usp_BreakGlass_Start"]
  end
  A1 --> AE[("audit.AuditEvent<br/>ledger, append-only")]
  A2 --> AE
  A3 --> AE
  A4 --> AE
  A4 --> BG[("audit.BreakGlassAccess<br/>ledger, append-only")]
  AE --> R["Read only through<br/>RPT-6, RPT-7, RPT-8"]
  BG --> R
  R --> PM["Practice Manager<br/>(System Admin sees RPT-8<br/>without patient identifiers)"]
```

`audit.AuditEvent` is one append-only **ledger table** (`LEDGER = ON (APPEND_ONLY = ON)`). The engine rejects
every `UPDATE` and `DELETE` on it, `dbo` included, and keeps a hash chain that exposes tampering. No role is
granted anything on the table. Procedures write the rows, and the reports are the only way to read them
(164.312(b); NFR-06).

**No audit row, no data.** Every `api` procedure that reads or changes patient data writes its audit row in
the same transaction. If the audit insert fails, the procedure fails and returns nothing. Reads sit in
temporary tables and return only after the commit, so cancelling a request cannot erase its row. Where the
row records a result count or a new entry's ID, it is written just after that step in the same transaction.
Procedures refuse a caller's transaction and switch implicit transactions off.

| Event | Written by | What is recorded |
|---|---|---|
| Sign-in, failure, lockout, sign-out, MFA enrolled | Django signal handlers calling `audit.usp_LogSecurityEvent` | User or attempted username, IP address, outcome |
| Account created, disabled, changed; password reset | Account procedures | Target and acting admin; never a password |
| Patient search | `api.usp_Patient_Search` | Result count only; search terms are names and birth dates, so they stay out |
| Chart view, create, update | Each `api` procedure | Patient, object type and ID, outcome |
| Report run | Each `rpt` procedure | Report ID and non-identifying filters |
| Record export | `rpt.usp_PatientExport` and the RPT-3 CSV | Patient, requester; `Export` |
| Break-glass | `api.usp_BreakGlass_Start` | Patient and typed reason |
| Access denied | Django's check or the procedure's own role check | What was attempted; outcome Denied |

**Columns:** `AuditEventId`, `OccurredAtUtc`, `StaffUserId`, `Username`, `RoleCode`, `EventType`, `PatientId`,
`ObjectType`, `ObjectId`, `Outcome`, `Detail`, `ClientIp`.

**Break-glass.** `audit.BreakGlassAccess` is a second ledger table, with one row per use: user, patient,
typed reason of at least 10 characters, start time, and an expiry 4 hours later as a backstop. The Nurse and
Medical Assistant read procedures check for an unexpired row before returning provider-level detail.

**Retention.** Rows can never be deleted, so the 6-year minimum (164.316(b)(2)(i); NFR-07) holds by
construction. **Not yet done:** ledger digest verification is not scheduled.

## 4.6 Roles and database permissions

```mermaid
flowchart TB
  APP["Django application"]
  APP -->|"sign-in, sessions, MFA"| WA["web_app"]
  APP -->|"by signed-in role"| RT
  subgraph RT["Runtime users (EXECUTE only)"]
    U1["rt_provider"] --> R1["role_provider"]
    U2["rt_nurse"] --> R2["role_nurse"]
    U3["rt_ma"] --> R3["role_ma"]
    U4["rt_frontdesk"] --> R4["role_frontdesk"]
    U5["rt_billing"] --> R5["role_billing"]
    U6["rt_manager"] --> R6["role_manager"]
    U7["rt_sysadmin"] --> R7["role_sysadmin"]
  end
  R1 & R2 & R3 & R4 & R5 & R6 & R7 -->|"EXECUTE"| PR["api and rpt procedures"]
  WA -->|"table access, web schema only"| WS[("web schema")]
  DEP["deploy (db_owner)<br/>setup and migrations,<br/>never at runtime"]
```

| Principal | Used by | Permissions |
|---|---|---|
| `deploy` | Setup scripts and Django migrations; never at runtime | `db_owner` |
| `web_app` | Django's sign-in machinery | `SELECT`, `INSERT`, `UPDATE`, `DELETE` on `web` only; `DELETE` on `StaffUser` and `UPDATE` on its `RoleCode` column denied; `EXECUTE` on `audit.usp_LogSecurityEvent` |
| `rt_provider`, `rt_nurse`, `rt_ma`, `rt_frontdesk`, `rt_billing`, `rt_manager`, `rt_sysadmin` | Clinical pages, chosen per request from the signed-in role | Member of exactly one `role_*` database role holding `EXECUTE` grants only |

These are contained users, so the same script builds the database locally and on Azure SQL. Passwords come
from environment variables at setup and never appear in the scripts.

**Each procedure double-checks the caller.** Every `api` and `rpt` procedure takes `@ActingUserId` and
confirms before doing anything that the user exists, is active, and holds the role matching the database
role making the call (`IS_ROLEMEMBER`). A disabled account's in-flight requests fail at the database, and a
bug that sends a Front Desk request down the Provider connection is caught.

**Procedures granted per role** (count of `EXECUTE` grants in `database/50_grants.sql`, `51_` and `52_` at the
submitted commit):

| Provider | Nurse | Medical Assistant | Front Desk | Billing | Practice Manager | System Admin |
|---:|---:|---:|---:|---:|---:|---:|
| 30 | 22 | 19 | 13 | 8 | 8 | 1 |

The access matrix itself is in [document 2, section 2.2](02-requirements-findings-decisions.md#22-role-access).
`50_grants.sql` is the executable version of that matrix.

**How it is tested.** The T-SQL test `t10_permissions.sql` impersonates each runtime user
(`EXECUTE AS USER`) and calls every procedure group. Every allowed cell must succeed and every other cell
must fail with error 229 (permission denied). That covers each cell of the matrix before any web page
uses it. The latest recorded runs check 416 to 432 role-and-procedure cells.

**Where the System Admin works.** Accounts live in `web.StaffUser`, beside the password hashes and authenticator
secrets that Django manages. Account creation, disabling and unlocking therefore run as Django pages on the
`web_app` connection, restricted to the System Admin role, and each writes an audit event. The role
administers identities and sees no patient data.

**Not used, and why.** Row-level security is unnecessary because no role is limited to a subset of patients;
access differs by kind of data, which the procedures enforce. Dynamic data masking adds little when no
runtime user can read a table. Always Encrypted would complicate the driver setup with no requirement behind
it. The application does encrypt one thing itself: authenticator secrets, with the key in application
configuration rather than the database.

## 4.7 Procedure contract rules

Every `api` and `rpt` procedure follows the same rules, and the SQL test suites check them:

1. Take `@ActingUserId`, and refuse an unknown, disabled or wrong-role user (the refusal is audited).
2. Refuse to run inside a caller's transaction, and turn implicit transactions off.
3. Write the audit row before the operation, or just after a step that produces an ID or a count, in the
   same transaction.
4. Commit before returning audited read results.
5. Use parameters only. No script builds SQL from strings.

Selected business rules chosen in the procedures:

| Rule | Procedure |
|---|---|
| A search needs two letters of the last name, a birth date or a phone number; at most 50 results | `usp_Patient_Search` |
| A "similar" patient: same birth date and a similar last name, or the same phone; overriding needs a listed reason | `usp_Patient_Register` |
| One open encounter per patient per practice day | `usp_Encounter_CheckIn` |
| No new or corrected vitals after signing; marking an error is still allowed | `usp_Vitals_Save`, `usp_Vitals_MarkError` |
| Signing needs note text and the version that was read | `usp_Encounter_Sign` |
| Only the assigned provider signs; another provider may take over an unsigned encounter with a reason of 10 or more characters | `usp_Encounter_TakeOver` |
| RPT-2 "above goal" means systolic or diastolic strictly above the goal | `rpt.usp_BloodPressureAboveGoal` |
| RPT-3's CSV is audited as `Export` through `@ForExport` | `rpt.usp_BillingEncounters` |
| RPT-8 includes denials; the System Admin sees no patient identifiers | `rpt.usp_SecurityEvents` |

## 4.8 Build order

The numbered scripts are re-runnable. Running them twice on an empty server is tested.

| Step | Runs as | What |
|---|---|---|
| `00`, `01` | Server admin | Allow contained users; create the database |
| `02`, `03` | Server admin | Schemas, seven roles, contained users |
| `04`, `05` | Server admin, through `scripts/enable_tde.sh` only | TDE certificate and database encryption key (skipped on Azure) |
| `manage.py migrate`, `seed_staff` | `deploy` | Django tables in `web`; synthetic staff |
| `10` to `13`, `14` | `deploy` | Reference, clinical, audit and settings tables; extra vitals columns |
| `20` | `deploy` | Internal views |
| `30` to `36` | `deploy` | Security, patient, encounter, clinical, settings, amendment and intake procedures |
| `40` | `deploy` | RPT-1 to RPT-9 |
| `50` to `52` | `deploy` | The access matrix as `EXECUTE` grants |
| `60`, `61` | `deploy` | Diagnosis codes, payers and settings; 1,000 invented patients and 5,000 encounters |

`./scripts/setup_local.sh` runs these in order and then the test suites. `scripts/azure_db.sh` runs the same
scripts against Azure SQL Database. The full description is in [database/README.md](../../database/README.md).

## 4.9 Questions Prof. Enke might ask

- **Why temporal tables and not triggers?** The engine does the copying, so the application cannot skip it, and
  the history query is one line.
- **Why can the audit table hold rows with no foreign key?** An audit insert must never fail because of another
  table. The procedures that write the rows validate the IDs first.
- **Why seven database users instead of one?** The matrix lives in grants that the engine enforces and a
  script can test. One user with a permission table would turn the matrix into data a bug could change.
- **How do you stop two people overwriting each other?** `rowversion`: an update with a stale version is refused.
- **Can anyone delete a clinical record?** No role has `DELETE` outside `web`. A mistake becomes
  `EnteredInError` with a reason, and its past versions stay in history.
