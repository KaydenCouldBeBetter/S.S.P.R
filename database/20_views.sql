-- Run as deploy. Internal helper views for the procedures. Nobody is granted anything on them.
-- Each one defines "current" in a single place, so entries in error can't slip into one screen
-- because a procedure forgot the filter.
SET NOCOUNT ON;
GO
CREATE OR ALTER VIEW clinical.vw_ActiveMedication
AS
SELECT m.MedicationId, m.PatientId, m.DrugName, m.DoseAmount, m.DoseUnit, m.Route, m.Frequency,
       m.StartDate, m.PrescriberStaffUserId, m.OutsidePrescriber, m.RowVer, m.ChangeReason,
       m.ValidFrom AS LastChangedAtUtc,
       u.first_name + N' ' + u.last_name AS LastChangedBy
FROM clinical.Medication AS m
JOIN web.StaffUser AS u ON u.id = m.ModifiedByStaffUserId
WHERE m.Status = 'Active';
GO
CREATE OR ALTER VIEW clinical.vw_ActiveAllergy
AS
SELECT AllergyId, PatientId, Allergen, AllergenType, Reaction, Severity, OnsetDate, RowVer
FROM clinical.Allergy
WHERE Status = 'Active';
GO
CREATE OR ALTER VIEW clinical.vw_ActiveProblem
AS
SELECT p.ProblemId, p.PatientId, p.DiagnosisCode, d.Description, d.Category, d.IsChronic,
       p.Comment, p.OnsetDate, p.RowVer
FROM clinical.Problem AS p
JOIN ref.DiagnosisCode AS d ON d.Code = p.DiagnosisCode
WHERE p.Status = 'Active';
GO
-- Vitals that count: entries in error are excluded.
CREATE OR ALTER VIEW clinical.vw_ValidVitals
AS
SELECT v.VitalsId, v.EncounterId, e.PatientId, v.TakenAt, v.SystolicMmHg, v.DiastolicMmHg,
       v.PulseBpm, v.TempF, v.WeightLb, v.HeightIn, v.SpO2Pct, v.RespRatePerMin, v.PainScore, v.Position,
       v.TakenByStaffUserId
FROM clinical.Vitals AS v
JOIN clinical.Encounter AS e ON e.EncounterId = v.EncounterId
WHERE v.Status = 'Active';
GO
CREATE OR ALTER VIEW clinical.vw_ActiveEncounterDiagnosis
AS
SELECT x.EncounterId, x.DiagnosisCode, x.[Sequence], d.Description
FROM clinical.EncounterDiagnosis AS x
JOIN ref.DiagnosisCode AS d ON d.Code = x.DiagnosisCode
WHERE x.Status = 'Active';
GO
