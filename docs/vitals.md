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

The numeric validation mirrors the database constraints. The rooming form
also flags valid readings using the staff-selected context.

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

## Pregnancy section

Staff select the context for the current entry. Currently pregnant applies
the rules below. The nonpregnant choice applies the adult BP categories when
the chart shows age 18 or older. Unknown, postpartum and other contexts use
neither policy. Pregnancy context and measurement conditions are used for
the warning and confirmation only.

| Reading | Pregnancy warning |
|---|---|
| Blood pressure | Amber at systolic ≥140 or diastolic ≥90 mmHg. Red severe-range alert at systolic ≥160 or diastolic ≥110 mmHg. |
| Low systolic blood pressure | Amber below 90 mmHg. |
| Pulse | Amber below 50 or above 120 beats/min. |
| Temperature | Amber at or above 100.4 °F. |
| SpO₂ | Amber below 95% if measured on room air at sea level. Otherwise the screen says the threshold was not assessed. |

Weight and height use the existing validation limits. The alerts describe
individual readings. Practice staff follow their escalation protocol and
can document a reading after acknowledging a warning.
[ACOG Practice Bulletin No. 222](https://s3.amazonaws.com/cdn.smfm.org/media/4542/ACOG_Gestational_Hypertension_and_Preeclampsia.pdf)
[AIM Maternal Early Warning resource kit](https://saferbirth.org/wp-content/uploads/2025_mews_implementation_resource_kit.pdf#page=25)
[National Partnership for Maternal Safety criteria](https://doi.org/10.1097/AOG.0000000000000480)
[CDC Hear Her warning signs](https://www.cdc.gov/hearher/maternal-warning-signs/index.html)

The confirmation uses the stacked registration receipt helper. Its digest
binds the action, login session, patient, encounter, normalized readings
and context. A receipt expires after five minutes and can be used once.
The patient banner, visit list, and history are audited reads through
existing clinical-role procedures. An opaque handle ties the workspace to
the current login session. Wrong-role requests write a minimal
`AccessDenied / RoomingVitals` event.

**Enke might ask why a confirmation has a receipt.** The receipt prevents
a different reading, encounter or pregnancy context from being saved under
a warning staff already reviewed. Only a digest is stored.

## Manual acceptance

1. As a Medical Assistant, open a checked-in synthetic patient from Patient
   search and select the encounter. Enter BP 150/110 and choose Currently
   pregnant. **Save vitals** shows a red severe-range alert. Choose
   **Go back and edit** and verify the inputs are still present.
2. Submit the same values again and choose **Save vitals** on **Check before saving**. History
   shows exactly one active reading. Mark that reading in error with a
   synthetic reason. History retains it with the new status. Expect one
   create and one update in the ledger, plus the audited reads.
3. Open the patient as a Provider. The history is visible and the entry
   form is absent. As Billing, verify the search offers no Open vitals
   action and a direct request to the workspace returns 403 with one
   `AccessDenied / RoomingVitals` event for the attempt.
