-- Run as deploy, after seed_staff. Code lists and practice settings. Not patient data.
-- Only missing rows are added, so a practice's own changes survive a re-run.
-- ICD-10-CM codes are published by CDC and CMS. This is a short list of common primary-care codes;
-- check the codes and wording against the current CDC list before relying on them.
SET NOCOUNT ON;
GO
INSERT ref.DiagnosisCode (Code, Description, Category, IsChronic)
SELECT v.Code, v.Description, v.Category, v.IsChronic
FROM (VALUES
    ('I10',     N'Essential (primary) hypertension', 'Hypertension', 1),
    ('E11.9',   N'Type 2 diabetes mellitus without complications', 'Diabetes', 1),
    ('E11.65',  N'Type 2 diabetes mellitus with hyperglycemia', 'Diabetes', 1),
    ('E78.5',   N'Hyperlipidemia, unspecified', 'Lipids', 1),
    ('E78.00',  N'Pure hypercholesterolemia, unspecified', 'Lipids', 1),
    ('E03.9',   N'Hypothyroidism, unspecified', 'Thyroid', 1),
    ('E66.9',   N'Obesity, unspecified', 'Weight', 1),
    ('J45.909', N'Unspecified asthma, uncomplicated', 'Respiratory', 1),
    ('J44.9',   N'Chronic obstructive pulmonary disease, unspecified', 'Respiratory', 1),
    ('I25.10',  N'Atherosclerotic heart disease of native coronary artery without angina pectoris', 'Cardiac', 1),
    ('I48.91',  N'Unspecified atrial fibrillation', 'Cardiac', 1),
    ('I50.9',   N'Heart failure, unspecified', 'Cardiac', 1),
    ('N18.30',  N'Chronic kidney disease, stage 3 unspecified', 'Kidney', 1),
    ('K21.9',   N'Gastro-esophageal reflux disease without esophagitis', 'Digestive', 1),
    ('F41.1',   N'Generalized anxiety disorder', 'Mental health', 1),
    ('F41.9',   N'Anxiety disorder, unspecified', 'Mental health', 1),
    ('F32.A',   N'Depression, unspecified', 'Mental health', 1),
    ('F33.1',   N'Major depressive disorder, recurrent, moderate', 'Mental health', 1),
    ('G43.909', N'Migraine, unspecified, not intractable, without status migrainosus', 'Neurology', 1),
    ('G47.00',  N'Insomnia, unspecified', 'Neurology', 0),
    ('M17.9',   N'Osteoarthritis of knee, unspecified', 'Musculoskeletal', 1),
    ('M19.90',  N'Unspecified osteoarthritis, unspecified site', 'Musculoskeletal', 1),
    ('M54.50',  N'Low back pain, unspecified', 'Musculoskeletal', 0),
    ('M25.561', N'Pain in right knee', 'Musculoskeletal', 0),
    ('J06.9',   N'Acute upper respiratory infection, unspecified', 'Respiratory', 0),
    ('J02.9',   N'Acute pharyngitis, unspecified', 'Respiratory', 0),
    ('J01.90',  N'Acute sinusitis, unspecified', 'Respiratory', 0),
    ('J20.9',   N'Acute bronchitis, unspecified', 'Respiratory', 0),
    ('J30.9',   N'Allergic rhinitis, unspecified', 'Respiratory', 0),
    ('H66.90',  N'Otitis media, unspecified, unspecified ear', 'Ear', 0),
    ('K59.00',  N'Constipation, unspecified', 'Digestive', 0),
    ('N39.0',   N'Urinary tract infection, site not specified', 'Urinary', 0),
    ('D64.9',   N'Anemia, unspecified', 'Blood', 0),
    ('E55.9',   N'Vitamin D deficiency, unspecified', 'Nutrition', 0),
    ('L30.9',   N'Dermatitis, unspecified', 'Skin', 0),
    ('R05.9',   N'Cough, unspecified', 'Symptom', 0),
    ('R51.9',   N'Headache, unspecified', 'Symptom', 0),
    ('R10.9',   N'Unspecified abdominal pain', 'Symptom', 0),
    ('R53.83',  N'Other fatigue', 'Symptom', 0),
    ('Z00.00',  N'Encounter for general adult medical examination without abnormal findings', 'Preventive', 0),
    ('Z23',     N'Encounter for immunization', 'Preventive', 0)
) AS v (Code, Description, Category, IsChronic)
WHERE NOT EXISTS (SELECT 1 FROM ref.DiagnosisCode AS d WHERE d.Code = v.Code);
GO
-- Payer names are invented.
INSERT ref.Payer (PayerName, PayerType)
SELECT v.PayerName, v.PayerType
FROM (VALUES
    (N'Sample Blue Ridge Health',        'Commercial'),
    (N'Sample Lakeside Mutual',          'Commercial'),
    (N'Sample Northfield Insurance',     'Commercial'),
    (N'Sample Medicare Plan',            'Medicare'),
    (N'Sample Medicaid Managed Care',    'Medicaid'),
    (N'Self-pay',                        'SelfPay')
) AS v (PayerName, PayerType)
WHERE NOT EXISTS (SELECT 1 FROM ref.Payer AS p WHERE p.PayerName = v.PayerName);
GO
DECLARE @manager int = (SELECT id FROM web.StaffUser WHERE username = N'lmercer');
IF @manager IS NULL
    THROW 50100, 'Run manage.py seed_staff before this script.', 1;

INSERT app.PracticeSetting (SettingKey, SettingValue, Description, ModifiedByStaffUserId)
SELECT v.SettingKey, v.SettingValue, v.Description, @manager
FROM (VALUES
    ('PracticeName',    N'Hollow Pine Family Medicine', N'Name shown on screens and reports'),
    ('TimeZone',        N'Eastern Standard Time',       N'Windows time zone name; covers daylight saving'),
    ('OfficeOpen',      N'08:00',                       N'Local opening time, for the after-hours flag'),
    ('OfficeClose',     N'17:00',                       N'Local closing time, for the after-hours flag'),
    ('BpGoalSystolic',  N'140',                         N'Blood pressure goal, systolic'),
    ('BpGoalDiastolic', N'90',                          N'Blood pressure goal, diastolic'),
    ('FollowUpMonths',  N'6',                           N'Months without a visit before follow-up is due')
) AS v (SettingKey, SettingValue, Description)
WHERE NOT EXISTS (SELECT 1 FROM app.PracticeSetting AS s WHERE s.SettingKey = v.SettingKey);
GO
