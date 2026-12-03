-- Checks on the synthetic data set (NFR-16). Run as sa, against db_lab2_test only.
-- Looks only at generated patients (IDs 1 to 1000), not at rows other tests add.
SET NOCOUNT ON;
IF DB_NAME() <> N'db_lab2_test' THROW 50100, 'Tests run only in db_lab2_test.', 1;
GO
DECLARE @n int;
SELECT @n = COUNT(*) FROM clinical.Patient WHERE PatientId <= 1000;
IF @n = 1000 PRINT 'PASS t40 1,000 synthetic patients'; ELSE PRINT CONCAT('FAIL t40 patients=', @n);
SELECT @n = COUNT(*) FROM clinical.Encounter WHERE EncounterId <= 5000 AND PatientId <= 1000;
IF @n = 5000 PRINT 'PASS t40 5,000 synthetic encounters'; ELSE PRINT CONCAT('FAIL t40 encounters=', @n);
SELECT @n = COUNT(*) FROM clinical.Patient WHERE PatientId <= 1000
  AND (Phone NOT LIKE '___55501__' OR PostalCode NOT LIKE '000__');
IF @n = 0 PRINT 'PASS t40 every phone and postal code is from the fictional ranges'; ELSE PRINT CONCAT('FAIL t40 real-looking contact rows=', @n);
SELECT @n = COUNT(*) FROM clinical.Encounter AS e
WHERE e.EncounterId <= 5000 AND e.Status = 'Signed'
  AND NOT EXISTS (SELECT 1 FROM clinical.EncounterNote AS x WHERE x.EncounterId = e.EncounterId);
IF @n = 0 PRINT 'PASS t40 every signed encounter has a note'; ELSE PRINT CONCAT('FAIL t40 signed without note=', @n);
SELECT @n = COUNT(*) FROM clinical.Encounter AS e
WHERE e.EncounterId <= 5000 AND e.Status = 'Signed'
  AND NOT EXISTS (SELECT 1 FROM clinical.EncounterDiagnosis AS d WHERE d.EncounterId = e.EncounterId);
IF @n BETWEEN 50 AND 300 PRINT CONCAT('PASS t40 some signed encounters lack codes, for the missing-codes report (', @n, ')');
ELSE PRINT CONCAT('FAIL t40 signed without codes=', @n);
SELECT @n = COUNT(*) FROM clinical.Medication AS m
WHERE m.PatientId <= 1000 AND (SELECT COUNT(*) FROM clinical.Medication FOR SYSTEM_TIME ALL AS h WHERE h.MedicationId = m.MedicationId) > 1;
IF @n >= 60 PRINT 'PASS t40 medications with a dose history exist'; ELSE PRINT CONCAT('FAIL t40 dose histories=', @n);
SELECT @n = COUNT(*) FROM (SELECT SettingKey FROM app.PracticeSetting) AS s;
IF @n = 7 PRINT 'PASS t40 practice settings are seeded'; ELSE PRINT CONCAT('FAIL t40 settings=', @n);
SELECT @n = COUNT(*) FROM ref.DiagnosisCode;
IF @n >= 40 PRINT 'PASS t40 diagnosis codes are seeded'; ELSE PRINT CONCAT('FAIL t40 codes=', @n);
GO
