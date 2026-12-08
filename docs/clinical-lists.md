# Medication and allergy reconciliation (US-14, US-15, US-18)

Open a synthetic patient from Patient search, then select Medications or
Allergies. Nurses and Providers can add entries, edit them with a reason, and
stamp each list as reviewed. Medical Assistants can read the lists and dose
history. Allergy entry requires a reaction and one of Mild, Moderate or Severe.
Inactive and entered-in-error entries remain available below the active list.
Future-date validation uses the server's UTC date. It does not use the clinic time zone.

The workspace keeps record identifiers in POST bodies and scopes them to the
session's selected patient. Save procedures take the original row version and
commit the change with the ledger event. Mark-in-error uses an expiring,
single-use receipt bound to the exact entry and submitted change. SQL supplies
the reconciliation actor and timestamp. The dose-history procedure returns each
temporal version with dose, frequency, status, actor, time and reason. Its
projection does not include the historical route. The allergy list shows the
latest change, including its reason, actor and time. There is no allergy history
procedure for earlier versions. Review stamps are patient-level in the web
flow. Repeated submissions may write more than one stamp. The Wave C MA difference flags
are outside these stories and have no write procedure in this contract.

**Enke might ask why the server sends the form's row version after re-reading
the entry.** The version identifies what the editor originally saw. Replacing
it with the freshly read version would allow a stale save to overwrite a change.

## Verify

Run `cd app && DJANGO_SETTINGS_MODULE=config.settings.local ../.venv/bin/python manage.py test clinical patients`
with the local environment loaded. Build the disposable database with
`./scripts/setup_local.sh db_lab2_clin`. Then run
`DB_NAME=db_lab2_clin .venv/bin/python app/tests/check_clinical_lists.py`
with the local environment and ODBC driver configured.

For manual acceptance, sign in as a Nurse, add a synthetic medication and
allergy, edit the dose with a reason, open History to compare both values, and
stamp both lists. As a Provider, open the same medication twice and verify a
second save from the original version returns 409. As a Medical Assistant,
verify the lists and history open and the edit and review controls are absent.
