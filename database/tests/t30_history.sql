-- History tests. Run as sa, against db_lab2_test only. Safe to run again.
SET NOCOUNT ON;
IF DB_NAME() <> N'db_lab2_test' THROW 50100, 'Tests run only in db_lab2_test.', 1;
GO
DECLARE @nurse int = (SELECT id FROM web.StaffUser WHERE username = N'jbeck');
DECLARE @provider int = (SELECT id FROM web.StaffUser WHERE username = N'mwhitcomb');

INSERT clinical.Patient (FirstName, LastName, DateOfBirth, SexAtBirth, AddressLine1, City, StateCode, PostalCode, Phone, ModifiedByStaffUserId)
VALUES (N'Test', N'History', '19700101', 'U', N'2 Example Road', N'Testville', 'NY', '00000', '6075550101', @nurse);
DECLARE @patient int = SCOPE_IDENTITY();

INSERT clinical.Medication (PatientId, DrugName, DoseAmount, DoseUnit, Route, Frequency, ModifiedByStaffUserId, ChangeReason)
VALUES (@patient, N'Lisinopril', 10, 'mg', 'Oral', N'daily', @nurse, N'started');
DECLARE @med int = SCOPE_IDENTITY();
DECLARE @first binary(8) = (SELECT RowVer FROM clinical.Medication WHERE MedicationId = @med);
WAITFOR DELAY '00:00:00.050';
UPDATE clinical.Medication SET DoseAmount = 20, ModifiedByStaffUserId = @provider, ChangeReason = N'blood pressure above goal'
WHERE MedicationId = @med;
WAITFOR DELAY '00:00:00.050';
UPDATE clinical.Medication SET DoseAmount = 30, ModifiedByStaffUserId = @provider, ChangeReason = N'still above goal'
WHERE MedicationId = @med;

-- The dose history query from the design (US-18)
DECLARE @history TABLE (Dose decimal(9,3), Reason nvarchar(200), ChangedBy nvarchar(301), ChangedAtUtc datetime2(3));
INSERT @history
SELECT m.DoseAmount, m.ChangeReason, u.first_name + N' ' + u.last_name, m.ValidFrom
FROM clinical.Medication FOR SYSTEM_TIME ALL AS m
JOIN web.StaffUser AS u ON u.id = m.ModifiedByStaffUserId
WHERE m.MedicationId = @med;

IF (SELECT STRING_AGG(CONVERT(varchar(10), CONVERT(int, Dose)), ',') WITHIN GROUP (ORDER BY ChangedAtUtc) FROM @history) = '10,20,30'
    PRINT 'PASS t30 every dose is returned in order';
ELSE PRINT 'FAIL t30 dose history';
IF  EXISTS (SELECT 1 FROM @history WHERE Dose = 10 AND Reason = N'started' AND ChangedBy = N'Jolene Beck')
AND EXISTS (SELECT 1 FROM @history WHERE Dose = 20 AND Reason = N'blood pressure above goal' AND ChangedBy = N'Maren Whitcomb')
    PRINT 'PASS t30 each version keeps its own user and reason';
ELSE PRINT 'FAIL t30 who and why';
IF (SELECT COUNT(*) FROM history.Medication WHERE MedicationId = @med) = 2
    PRINT 'PASS t30 past versions are in the history schema';
ELSE PRINT 'FAIL t30 history table rows';
IF (SELECT RowVer FROM clinical.Medication WHERE MedicationId = @med) <> @first
    PRINT 'PASS t30 the row version changes on update, so a stale save can be detected';
ELSE PRINT 'FAIL t30 row version unchanged';
GO
