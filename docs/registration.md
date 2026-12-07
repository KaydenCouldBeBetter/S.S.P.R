# Front Desk registration (US-08)

Front Desk submits demographics to the existing `api.usp_Patient_Register`
procedure. A new patient opens in the Front Desk workspace. A similar surname
with the same date of birth, or the same phone number, shows likely matches
without inserting a row. The duplicate search audit records only the result
count.

After reviewing the matches, Front Desk can confirm using **Shared household
phone** or **Verified distinct patient**. These are the only override values
sent to SQL Server. The ledger records the fixed reason and the new patient ID.
Other staff roles are refused, and the Django entry point writes one denial
without patient data.

A warning issues an opaque five-minute token. Its expiring server-side record
stores a keyed digest tied to the normalized form data, the signed-in staff
member, and the login session. The confirmation deletes the matching unexpired
record before calling SQL Server. Only one request can claim that record. If
the details change or the token expires, staff must check for duplicates again.
If the outcome of a write is uncertain, search for the patient before retrying.

**Enke might ask whether the token contains a date of birth or phone number.**
It carries neither. The token identifies the expiring record, and the stored
digest shows whether the original details match without storing those details
in the session table.

## Verify

- `python app/manage.py test patients` checks form validation and procedure bindings.
- `./scripts/setup_local.sh db_lab2_test` includes the SQL Server and Django
  registration checks. They verify the two duplicate triggers, reason auditing,
  MFA, CSRF, expired and replayed confirmations, concurrent receipt claims,
  Billing denial, and successful handoff to check-in.
- For manual acceptance, sign in as synthetic Front Desk (`rfontaine`) with MFA
  and select **Register a patient**. Enter an existing synthetic patient's
  phone number with different demographics. Verify the warning shows the
  matching record and leaves the patient count unchanged. Choose **Shared
  household phone**, then select **Register separate patient**. Verify that
  the new patient's check-in page opens and that `DuplicateOverride` records
  the fixed reason beside the new patient ID. Replaying the original
  confirmation must leave the patient count unchanged. Sign in separately as
  synthetic Billing (`sivers`) and open `/patients/register/`. Expect a refusal
  and one patient-free denial event. Record manual acceptance separately.
