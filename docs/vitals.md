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
- `Vitals_MarkError` takes a reading ID and reason. The Django service
  derives the patient from the selected encounter, then checks the reading
  and encounter IDs against the audited list before sending the mutation.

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

## High blood pressure warnings

The rooming warning policy uses the 2025 U.S. AHA/ACC guideline for
nonpregnant adults and takes the higher category of the two readings.
The flag describes the entered measurement. These rules cover high BP
only. They do not assess low BP or diagnose hypertension.
[AHA/ACC guideline](https://professional.heart.org/en/science-news/2025-high-blood-pressure-guideline/top-things-to-know)
[AHA reading categories](https://www.heart.org/en/health-topics/high-blood-pressure/understanding-blood-pressure-readings/)

| Reading category | Cutoff in mmHg | Screen behavior |
|---|---|---|
| Elevated | Systolic 120–129 with diastolic below 80 | Small amber indicator with a text label |
| Stage 1 range | Systolic 130–139 or diastolic 80–89 | Small amber indicator with a text label |
| Stage 2 range | Systolic at least 140 or diastolic at least 90 | Prominent amber warning and confirmation |
| Severe range | Systolic above 180 or diastolic above 120 | Red warning with a distinct icon, explicit severity label, and confirmation |

The adult categories require confirmed applicability. The database supplies
date of birth but no pregnancy context. The rooming form must distinguish
an unassessed reading from a reading with no high-BP flag. SQL limits for
acceptable measurement values remain independent of this warning policy.
