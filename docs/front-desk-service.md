# Front Desk service contract (US-09 and US-10)

`patients.front_desk` gives a signed-in, active Front Desk staff user the
contact, insurance and check-in operations for a selected patient. It gets the
actor ID from the staff user and sends bound parameters through
`rt_frontdesk` with autocommit enabled. Every call binds `@ActingUserId int` and
leaves the optional `@ClientIp varchar(45)` at its SQL default of NULL.

| Operation | Procedure and remaining parameters | Return | Ledger event on success |
|---|---|---|---|
| `get_patient` | `api.usp_Patient_Get` with PatientId int | One row. The service returns PatientId, FirstName, MiddleName, LastName, DateOfBirth, AddressLine1, AddressLine2, City, StateCode, PostalCode, Phone, IsActive and binary RowVer (8 bytes). The procedure also returns MRN, SexAtBirth and InactiveReason, which the service drops. | View/Patient with PatientId and ObjectId |
| `update_contact` | `api.usp_Patient_UpdateContact` with PatientId int, RowVer binary(8), FirstName nvarchar(50), LastName nvarchar(60), AddressLine1 nvarchar(100), City nvarchar(60), StateCode char(2), PostalCode varchar(10), Phone varchar(10), optional MiddleName nvarchar(50), AddressLine2 nvarchar(100) and ChangeReason nvarchar(200) | No result set and no new RowVer. The next edit needs a fresh read. | Update/Patient with PatientId and ObjectId |
| `list_payers` | `api.usp_Payer_List` | Zero or more rows with PayerId, PayerName, PayerType in payer name order. | View/PayerList |
| `list_insurance` | `api.usp_Insurance_List` with PatientId int | Zero or more rows with InsuranceId, PayerId, PayerName, MemberId, GroupNumber, SubscriberRelationship, CoverageRank, EffectiveDate, EndDate, IsActive. Active rows are first, then sorted by coverage rank within each group. | View/Insurance with PatientId |
| `save_insurance` | `api.usp_Insurance_Save` with PatientId int, PayerId int, MemberId varchar(30), SubscriberRelationship varchar(10), CoverageRank tinyint, EffectiveDate date, optional InsuranceId int, GroupNumber varchar(30), EndDate date, IsActive bit (defaults to true) and ChangeReason nvarchar(200), plus SavedInsuranceId int OUTPUT | Positive saved insurance ID. NULL InsuranceId creates a plan. An existing ID must belong to PatientId. | Create or Update/Insurance with PatientId and the saved ObjectId |
| `list_providers` | `api.usp_Provider_List` | Zero or more active providers with StaffUserId, FirstName, LastName, Credentials in last name, first name order. | View/ProviderList |
| `check_in` | `api.usp_Encounter_CheckIn` with PatientId int, ProviderStaffUserId int, NewEncounterId int OUTPUT | Positive ID of the new CheckedIn encounter. SQL Server determines the practice day and checks for an open encounter on that day. | Create/Encounter with PatientId and the new ObjectId |

Multirow reads return lists of dictionaries keyed by SQL column name. The
procedures commit audited reads before sending results. For writes, data and the
success audit commit together. The service drains all results and only returns
success after the last set, including for OUTPUT batches and contact updates.
The two OUTPUT batches emit one named, one-column result set after EXEC.
When saving contact details, the caller passes the patient's existing first,
middle and last names from the audited read alongside the submitted row
version, because the procedure writes all three names.
Insurance validates member and group identifiers against the database's
varchar code page and byte limit before passing them to the procedure.

Local role denials stop before any clinical SQL connection is selected. When a
view refuses an authenticated staff member for their role, it calls
`audit_web_role_denial` with a fixed `FrontDeskOperation` label before returning
the denial. The audit call uses `web_app`, sends no patient data, and raises
`FrontDeskUnavailable` if it cannot write. A refusal already logged by the
procedure needs no second audit call. At the database, the actor check records
`AccessDenied` before raising 50001. Error 229
also maps to access denied and can arise at the grant check before the procedure
runs. Error 50003 is a missing record, 50004 an out-of-date contact edit, 50005
a state conflict, and 50006 invalid input. For check-in, 50005 covers both an
inactive patient and an existing open encounter today. For insurance it covers
an occupied active coverage rank. Invalid input and state refusals do not commit
success audit rows. The service surfaces fixed messages and leaves all writes
and audit rows to SQL Server.

**Why does contact require a RowVer while insurance takes a patient and plan
ID?** Contact checks that the submitted version is still current. Insurance
checks that the plan belongs to the selected patient and records changes in
temporal history. The current insurance procedure accepts no version token, so
an otherwise valid later edit can overwrite an earlier one.

## Acceptance checks

- Isolated Django tests cover role and transaction refusal, bound arguments,
  result shape and draining, error mapping, and validation of the procedure
  input widths and formats.
- `./scripts/setup_local.sh db_lab2_test` runs `app/tests/check_front_desk.py`
  through the real runtime driver. It checks both output IDs, exact ledger
  rows, temporal history, stale contact, wrong-patient insurance, duplicate
  check-in, invalid provider, and role denial.
- The HTTP tests use the normal Django search, MFA and workspace routes against
  the disposable SQL Server. They verify CSRF, stale contact, insurance ID
  tampering, duplicate check-in, and a Billing denial with one ledger event.
- For manual acceptance, sign in as synthetic Front Desk (`rfontaine`) and
  complete MFA. Search by the last-name prefix of a seeded synthetic patient
  without an open encounter for today and select **Open check-in**. Confirm or
  save contact, open or add an insurance policy, choose an active provider and
  select **Check in patient**. Confirm the success message and a `CheckedIn`
  encounter. Submit check-in again to verify the conflict. Sign in separately
  as synthetic Billing (`sivers`) and open the same internal-ID workspace URL.
  Expect a refusal and one `AccessDenied` ledger row with no patient data.
  Record the date, roles, and result separately from automated evidence.

The provisional screen keeps contact and check-in on the left and insurance in
expandable policies on the right on wide screens, then stacks the sections on
narrow screens. All three actions submit to the same workspace URL and show a
confirmation after redirect. Compare these presentation choices with the
approved mockup when it arrives.
