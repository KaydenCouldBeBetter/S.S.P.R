"""Live SQL checks for amendments and Today, run by the API coverage suite.

Use real role aliases to distinguish grant denials from durable actor denials.
Enke might ask how the original is preserved. Compare the note and its temporal
history before and after recording final decisions.
"""


def run_checks(*, query, audit_mark, audit_since, succeeds, fails, denied_and_logged, report, staff,
               patient, other, encounter):
    desk = ("rt_frontdesk", staff("rfontaine"))
    billing = ("rt_billing", staff("sivers"))
    manager = ("rt_manager", staff("lmercer"))
    nurse = ("rt_nurse", staff("jbeck"))
    ma = ("rt_ma", staff("tsalas"))
    doctor = ("rt_provider", staff("mwhitcomb"))
    cover = ("rt_provider", staff("dokafor"))

    day = query("""
    DECLARE @Zone nvarchar(128) = ISNULL(
        (SELECT SettingValue FROM app.PracticeSetting WHERE SettingKey = 'TimeZone'), N'Eastern Standard Time');
    DECLARE @Day date = CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE @Zone);
    SELECT @Day AS PracticeDate, DATEADD(day, 1, @Day) AS Tomorrow,
           CONVERT(datetime2(0), CONVERT(datetime2(0), @Day) AT TIME ZONE @Zone AT TIME ZONE 'UTC') AS StartUtc;
    """)[0]
    record_proc, list_proc, worklist_proc = "usp_Amendment_Record", "usp_Amendment_List", "usp_Worklist_List"
    amendment = dict(PatientId=patient, EncounterId=encounter, RequestedOn=day["PracticeDate"],
                     RequestedBy="Synthetic requester", TargetDescription="Visit note",
                     AmendmentText="Synthetic requested correction", Decision="Accepted")
    non_provider = (nurse, ma, desk, billing, manager, ("rt_sysadmin", staff("itcontract")), ("default", doctor[1]))
    for role in non_provider:
        fails(f"{role[0]} cannot record an amendment", 229, role, record_proc, **amendment)
    for role in (ma, desk, billing, non_provider[-2], non_provider[-1]):
        fails(f"{role[0]} cannot list amendments", 229, role, list_proc, PatientId=patient)
    for role in (desk, billing, manager, non_provider[-2], non_provider[-1]):
        fails(f"{role[0]} cannot list Today", 229, role, worklist_proc)

    denied_and_logged("record rejects a mismatched actor", (doctor[0], nurse[1]), record_proc, **amendment)
    denied_and_logged("list rejects a mismatched actor", (nurse[0], doctor[1]), list_proc, PatientId=patient)
    for role in (nurse, ma):
        denied_and_logged(f"{role[0]} cannot apply the Provider filter", role, worklist_proc, MineOnly=1)

    mark = audit_mark()
    for changes, error, label in (
        ({"Decision": "Denied"}, 50006, "denied amendment requires a ground"),
        ({"Decision": "Denied", "DenialReason": "Synthetic free text"}, 50006, "arbitrary denial ground is refused"),
        ({"DenialReason": "AccurateAndComplete"}, 50006, "accepted amendment cannot carry a denial ground"),
        ({"PatientId": other}, 50003, "an amendment cannot link another patient's encounter"),
        ({"RequestedOn": day["Tomorrow"]}, 50006, "a future request is refused"),
        ({"AmendmentText": " \t\n"}, 50006, "a whitespace-only correction is refused"),
    ):
        fails(label, error, doctor, record_proc, **(amendment | changes))
    report(not audit_since(mark), "invalid amendment inputs write no success audit")

    original_sql = "SELECT NoteText, Assessment, PlanText, RowVer FROM clinical.EncounterNote WHERE EncounterId = %s"
    history_sql = "SELECT COUNT(*) AS Versions FROM history.EncounterNote WHERE EncounterId = %s"
    original, versions = query(original_sql, [encounter]), query(history_sql, [encounter])
    mark = audit_mark()
    _, amendment_id = succeeds("Provider appends the requested correction", doctor, record_proc,
                                ("NewAmendmentId", "int"), **amendment)
    _, denied_id = succeeds("Provider records a chart-wide denial", doctor, record_proc, ("NewAmendmentId", "int"),
                             **(amendment | {"EncounterId": None, "Decision": "Denied", "DenialReason": "AccurateAndComplete"}))
    rows = audit_since(mark)
    report(len(rows) == 2 and {row["ObjectId"] for row in rows} == {amendment_id, denied_id}
           and all(row["EventType"] == "Create" and row["ObjectType"] == "Amendment"
                   and row["PatientId"] == patient and row["Detail"] is None for row in rows),
           "amendment Create audit identifies the entries without request text")
    report(bool(original) and query(original_sql, [encounter]) == original and query(history_sql, [encounter]) == versions,
           "both decisions preserve the original note and its temporal versions")
    for role in (doctor, nurse, manager):
        mark = audit_mark()
        sets, _ = succeeds(f"{role[0]} reads the amendment list", role, list_proc, PatientId=patient)
        amendments = {row["AmendmentId"]: row for row in sets[0]} if sets else {}
        accepted, denied = amendments.get(amendment_id, {}), amendments.get(denied_id, {})
        report(accepted.get("EncounterId") == encounter and accepted.get("RequestedOn") == day["PracticeDate"]
               and accepted.get("RequestedBy") == amendment["RequestedBy"] and bool(accepted.get("RecordedBy"))
               and denied.get("EncounterId", -1) is None and denied.get("DenialReason") == "AccurateAndComplete",
               f"{role[0]} sees request information, the visit link and the chart-wide denial")
        rows = audit_since(mark)
        report(len(rows) == 1 and rows[0]["EventType"] == "View" and rows[0]["ObjectType"] == "AmendmentList"
               and rows[0]["PatientId"] == patient and rows[0]["Detail"] is None,
               f"{role[0]} amendment View audit omits request text")

    queue_patients = {}
    for label, day_offset, provider_id, status in (
        ("waiting", 0, doctor[1], "CheckedIn"),
        ("signed", 0, doctor[1], "Signed"),
        ("other_provider", 0, cover[1], "Roomed"),
        ("cancelled", 0, doctor[1], "Cancelled"),
        ("yesterday", -1, doctor[1], "CheckedIn"),
    ):
        queue_id = query("""
            INSERT clinical.Patient (FirstName, LastName, DateOfBirth, SexAtBirth, AddressLine1,
                                     City, StateCode, PostalCode, Phone, ModifiedByStaffUserId)
            OUTPUT inserted.PatientId AS Id
            VALUES (N'Synthetic', N'Worklist Fixture', '19900102', 'U', N'1 Example Road',
                    N'Testville', 'NY', '00000', '0000000000', %s)
            """, [desk[1]])[0]["Id"]
        queue_patients[label] = queue_id
        query("""
            DECLARE @Status varchar(12) = %s;
            DECLARE @CheckIn datetime2(0) = DATEADD(day, %s, CONVERT(datetime2(0), %s));
            INSERT clinical.Encounter (PatientId, ProviderStaffUserId, CheckedInByStaffUserId, ModifiedByStaffUserId,
                                       CheckInAt, Status, SignedAt, SignedByStaffUserId, ChiefComplaint, IntakeNotes)
            VALUES (%s, %s, %s, %s, @CheckIn, @Status,
                    CASE WHEN @Status = 'Signed' THEN @CheckIn END,
                    CASE WHEN @Status = 'Signed' THEN %s END,
                    N'Synthetic complaint', N'Synthetic intake')
            """, [status, day_offset, day["StartUtc"], queue_id, provider_id, desk[1], desk[1], provider_id])

    for role, mine in ((doctor, 0), (doctor, 1), (nurse, 0), (ma, 0)):
        mark = audit_mark()
        sets, _ = succeeds(f"{role[0]} reads Today with MineOnly={mine}", role, worklist_proc, MineOnly=mine)
        queue = sets[1] if len(sets) == 2 else []
        fixtures = {row["PatientId"]: row for row in queue if row["PatientId"] in queue_patients.values()}
        expected = {"waiting", "signed"} if mine else {"waiting", "signed", "other_provider"}
        report(len(sets) == 2 and sets[0] == [{"PracticeDate": day["PracticeDate"]}]
               and set(fixtures) == {queue_patients[label] for label in expected},
               f"{role[0]} MineOnly={mine} respects practice date, status and provider assignment")
        waiting = fixtures.get(queue_patients["waiting"], {})
        signed = fixtures.get(queue_patients["signed"], {})
        # Reason for visit (spec 08 §9.3) is the one clinical column: the intake chief complaint, for the
        # clinical roles that run this procedure. No note, vitals or intake notes.
        report(set(waiting) == {"PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth", "Age", "MRN",
                               "CheckInLocal", "MinutesWaiting", "Status", "ProviderName", "ReasonForVisit"}
               and waiting.get("Status") == "CheckedIn" and waiting["MinutesWaiting"] >= 0
               and waiting["CheckInLocal"].hour == 0 and signed.get("Status") == "Signed"
               and signed.get("MinutesWaiting", -1) is None
               and waiting.get("ReasonForVisit") == "Synthetic complaint",
               f"{role[0]} MineOnly={mine} has the queue projection with only the reason for visit")
        rows = audit_since(mark)
        report(len(rows) == 1 and rows[0]["EventType"] == "View" and rows[0]["ObjectType"] == "Worklist"
               and rows[0]["PatientId"] is None and rows[0]["Detail"] == f"rows={len(queue)}",
               f"{role[0]} MineOnly={mine} worklist audit contains only the row count")
