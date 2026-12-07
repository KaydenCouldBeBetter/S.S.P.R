# Rooming vitals service (US-11)

The vitals service uses the existing SQL Server role connections. Medical
Assistants and Nurses can record, correct, and mark readings in error.
Providers, Nurses, and Medical Assistants can list the audited readings
for a patient. SQL validates the acting role and owns the write and its
ledger event in one transaction.

- `Vitals_Save` returns the saved reading ID. A correction requires a
  reason and must use the same encounter. SQL keeps the previous version.
- `Vitals_List` returns the patient's readings across encounters, including
  readings marked in error. Opening this data writes a view event.
- `Vitals_MarkError` takes a reading ID and reason. Before calling it,
  the web flow needs to derive the patient from its selected encounter,
  then check the reading and encounter IDs against the audited list. SQL
  currently accepts only the reading ID for this procedure.

**Enke might ask why marking a reading in error keeps the row.** It
preserves the original measurement and the correction trail. Normal
clinical views can omit it while staff can still inspect the history.

## Verify

Run `python app/manage.py test patients clinical` for isolated checks.
After `./scripts/setup_local.sh db_lab2_test`, with the disposable database
selected and `DJANGO_SETTINGS_MODULE=config.settings.validation_local`,
run `python app/tests/check_vitals.py`. The live check verifies role
access, result IDs, reassociation denial, history, and minimal ledger
events with synthetic data.

The numeric validation mirrors the database constraints. Unusual-vitals
warnings and confirmation belong to the rooming flow and still need
approved warning rules and manual acceptance.
