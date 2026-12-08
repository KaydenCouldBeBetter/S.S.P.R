"""Behavior tests for every api and rpt procedure, through each role's real database sign-in.

Each successful call is also checked for a new audit row, and the run fails if any api procedure
was never exercised. Writes synthetic data, so it runs only against db_lab2_test.
Run through scripts/setup_local.sh db_lab2_test.
"""
import os
import random
import re
import string
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_api writes test data and runs only with DB_NAME=db_lab2_test")

django.setup()

from django.db import DatabaseError, connections, transaction  # noqa: E402

from accounts.models import StaffUser  # noqa: E402

failures = 0
exercised = set()


def report(ok, text, detail=""):
    global failures
    failures += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'} api {text}" + (f" ({detail})" if detail and not ok else ""))


def query(sql, params=()):
    """Direct read or setup as deploy, to inspect what the procedures did."""
    with connections["deploy"].cursor() as cursor:
        cursor.execute(sql, params)
        if not cursor.description:
            return []
        columns = [c[0] for c in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def audit_mark():
    return query("SELECT ISNULL(MAX(AuditEventId), 0) AS m FROM audit.AuditEvent")[0]["m"]


def audit_since(mark):
    return query("SELECT * FROM audit.AuditEvent WHERE AuditEventId > %s ORDER BY AuditEventId", [mark])


def execute(alias, procedure, out=None, **params):
    """EXEC a procedure with parameters. Procedure and parameter names are constants in this file;
    every value is passed as a parameter. Returns (result sets, output value)."""
    values = {name: value for name, value in params.items() if value is not None}
    arguments = [f"@{name} = %s" for name in values]
    before, after = "SET NOCOUNT ON; ", ""
    if out:
        before += f"DECLARE @out {out[1]}; "
        arguments.append(f"@{out[0]} = @out OUTPUT")
        after = "; SELECT @out AS out_value"
    statement = f"{before}EXEC {procedure} {', '.join(arguments)}{after}"
    sets = []
    with connections[alias].cursor() as cursor:
        cursor.execute(statement, list(values.values()))
        while True:  # drain every result set, so a late error isn't missed
            if cursor.description:
                columns = [c[0] for c in cursor.description]
                sets.append([dict(zip(columns, row)) for row in cursor.fetchall()])
            if not cursor.nextset():
                break
    value = sets.pop()[0]["out_value"] if out else None
    return sets, value


def qualified(procedure):
    return procedure if "." in procedure else f"api.{procedure}"


def succeeds(text, who, procedure, out=None, **params):
    alias, actor = who
    mark = audit_mark()
    try:
        sets, value = execute(alias, qualified(procedure), out, ActingUserId=actor, **params)
    except DatabaseError as error:
        report(False, text, str(error)[-200:])
        return [], None
    exercised.add(qualified(procedure))
    rows = [row for row in audit_since(mark) if row["StaffUserId"] == actor]
    report(bool(rows), text, "no audit row was written")
    if out and isinstance(value, int):  # a procedure that returns an ID must also have logged it
        report(any(row["ObjectId"] == value for row in rows), f"{text}: the audit row names the entry")
    return sets, value


def fails(text, number, who, procedure, out=None, **params):
    alias, actor = who
    try:
        execute(alias, qualified(procedure), out, ActingUserId=actor, **params)
    except DatabaseError as error:
        report(f"({number})" in str(error), text, str(error)[-200:])
        return
    report(False, text, f"expected error {number}, but the call succeeded")


def denied_and_logged(text, who, procedure, **params):
    mark = audit_mark()
    fails(text, 50001, who, procedure, **params)
    rows = [r for r in audit_since(mark) if r["EventType"] == "AccessDenied" and r["StaffUserId"] == who[1]]
    report(len(rows) == 1, f"{text}: the denial is in the audit log")


def staff(username):
    return StaffUser.objects.using("deploy").get(username=username).pk


desk = ("rt_frontdesk", staff("rfontaine"))
billing = ("rt_billing", staff("sivers"))
manager = ("rt_manager", staff("lmercer"))
nurse = ("rt_nurse", staff("jbeck"))
ma = ("rt_ma", staff("tsalas"))
doctor = ("rt_provider", staff("mwhitcomb"))
cover = ("rt_provider", staff("dokafor"))

for code, description in (("I10", "Essential (primary) hypertension"),
                          ("E11.9", "Type 2 diabetes mellitus without complications")):
    query("IF NOT EXISTS (SELECT 1 FROM ref.DiagnosisCode WHERE Code = %s) "
          "INSERT ref.DiagnosisCode (Code, Description) VALUES (%s, %s)", [code, code, description])
query("IF NOT EXISTS (SELECT 1 FROM ref.Payer WHERE PayerName = N'Example Health Plan') "
      "INSERT ref.Payer (PayerName, PayerType) VALUES (N'Example Health Plan', 'Commercial')")

# --- Patients and insurance -------------------------------------------------------------------
last = "Zz" + "".join(random.choices(string.ascii_lowercase, k=10))
born = date(random.randint(1940, 2000), random.randint(1, 12), random.randint(1, 28))
phone = "000" + "".join(random.choices(string.digits, k=7))
new_patient = dict(FirstName="Testa", LastName=last, DateOfBirth=born, SexAtBirth="F",
                   AddressLine1="3 Example Road", City="Testville", StateCode="NY", PostalCode="00000", Phone=phone)

mark = audit_mark()
with transaction.atomic(using="deploy"):
    lock_result = query(
        "DECLARE @result int; EXEC @result = sys.sp_getapplock "
        "@Resource = N'PatientRegister', @LockMode = 'Exclusive', @LockOwner = 'Transaction', @LockTimeout = 0; "
        "SELECT @result AS LockResult"
    )[0]["LockResult"]
    report(lock_result >= 0, "a separate connection holds the registration lock")
    with connections[desk[0]].cursor() as cursor:
        cursor.execute("SET LOCK_TIMEOUT 0")
        try:
            fails("registration stops when the application lock is unavailable", 50005, desk,
                  "usp_Patient_Register", **new_patient)
        finally:
            cursor.execute("SET LOCK_TIMEOUT -1")
report(not query("SELECT PatientId FROM clinical.Patient WHERE LastName = %s", [last])
       and not audit_since(mark), "a failed lock attempt creates neither a patient nor an audit row")

_, patient = succeeds("Front Desk registers a patient", desk, "usp_Patient_Register",
                      ("NewPatientId", "int"), **new_patient)
similar = dict(new_patient, LastName=last + "x", Phone="000" + "".join(random.choices(string.digits, k=7)))
sets, blocked = succeeds("a look-alike registration returns the matches", desk, "usp_Patient_Register",
                         ("NewPatientId", "int"), **similar)
report(blocked is None and any(r["PatientId"] == patient for r in sets[0]),
       "nothing is created until a reason is given")
mark = audit_mark()
_, other = succeeds("an override with a reason registers the patient", desk, "usp_Patient_Register",
                    ("NewPatientId", "int"), OverrideReason="Confirmed twin of the listed patient", **similar)
report(other is not None and any(
    r["EventType"] == "DuplicateOverride" and r["Detail"] == "Confirmed twin of the listed patient"
    for r in audit_since(mark)), "the override reason is logged")

mark = audit_mark()
sets, _ = succeeds("Front Desk searches by partial last name and birth date", desk, "usp_Patient_Search",
                   LastNamePrefix=last[:6], DateOfBirth=born)
report({r["PatientId"] for r in sets[0]} == {patient, other}, "search finds both patients")
report(set(sets[0][0]) == {"PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth", "Phone"},
       "search results show name, birth date and phone only")
row = audit_since(mark)[-1]
report(row["Detail"] == "results=2" and last[:6] not in str(row), "the search terms are not logged")
fails("a one-letter search is refused", 50006, desk, "usp_Patient_Search", LastNamePrefix="Z")
sets, _ = succeeds("a typed wildcard is matched literally", desk, "usp_Patient_Search", LastNamePrefix="%%")
report(sets[0] == [], "the wildcard returns nothing")
sets, _ = succeeds("the Practice Manager looks up a patient", manager, "usp_Patient_Lookup", LastNamePrefix=last[:6])
report("Phone" not in sets[0][0], "the manager's lookup has no phone number")
fails("the manager cannot run the full search", 229, manager, "usp_Patient_Search", LastNamePrefix=last[:6])

sets, _ = succeeds("Billing reads demographics", billing, "usp_Patient_Get", PatientId=patient)
version = bytes(sets[0][0]["RowVer"])
contact = dict(PatientId=patient, FirstName="Testa", LastName=last, AddressLine1="4 Example Road",
               City="Testville", StateCode="NY", PostalCode="00000", Phone=phone)
succeeds("Front Desk updates the address", desk, "usp_Patient_UpdateContact", RowVer=version, **contact)
fails("a stale save is rejected", 50004, desk, "usp_Patient_UpdateContact", RowVer=version, **contact)
report(query("SELECT COUNT(*) AS n FROM clinical.Patient FOR SYSTEM_TIME ALL WHERE PatientId = %s",
             [patient])[0]["n"] == 2, "the old address is in history")

sets, _ = succeeds("Front Desk lists payers", desk, "usp_Payer_List")
payer = sets[0][0]["PayerId"]
plan = dict(PatientId=patient, PayerId=payer, MemberId="SYN000001", SubscriberRelationship="Self",
            CoverageRank=1, EffectiveDate=date(2026, 1, 1))
succeeds("Front Desk adds insurance", desk, "usp_Insurance_Save", ("SavedInsuranceId", "int"), **plan)
fails("a second active primary plan is refused", 50005, desk, "usp_Insurance_Save", **plan)
sets, _ = succeeds("Billing reads insurance", billing, "usp_Insurance_List", PatientId=patient)
report(len(sets[0]) == 1, "one plan is listed")
fails("Billing cannot change insurance", 229, billing, "usp_Insurance_Save", **plan)

# --- Check-in and rooming ---------------------------------------------------------------------
sets, _ = succeeds("Front Desk lists providers", desk, "usp_Provider_List")
report(doctor[1] in {r["StaffUserId"] for r in sets[0]}, "providers are offered at check-in")
fails("check-in to a non-provider is refused", 50006, desk, "usp_Encounter_CheckIn",
      PatientId=patient, ProviderStaffUserId=nurse[1])
_, encounter = succeeds("Front Desk checks the patient in", desk, "usp_Encounter_CheckIn",
                        ("NewEncounterId", "int"), PatientId=patient, ProviderStaffUserId=doctor[1])
fails("a second check-in the same day is refused", 50005, desk, "usp_Encounter_CheckIn",
      PatientId=patient, ProviderStaffUserId=doctor[1])
fails("a Provider cannot check a patient in", 229, doctor, "usp_Encounter_CheckIn",
      PatientId=patient, ProviderStaffUserId=doctor[1])
sets, _ = succeeds("Front Desk lists encounters", desk, "usp_Encounter_List", PatientId=patient)
report(not {"ChiefComplaint", "IntakeNotes", "NoteText"} & set(sets[0][0]), "headers carry no clinical content")
succeeds("Billing reads an encounter header", billing, "usp_Encounter_Get", EncounterId=encounter)
denied_and_logged("an MA cannot start the provider's part of the visit", ma, "usp_Encounter_SetStatus",
                  EncounterId=encounter, NewStatus="InProgress")
succeeds("an MA marks the patient roomed", ma, "usp_Encounter_SetStatus", EncounterId=encounter, NewStatus="Roomed")

_, vitals = succeeds("an MA records vitals", ma, "usp_Vitals_Save", ("SavedVitalsId", "int"),
                     EncounterId=encounter, SystolicMmHg=128, DiastolicMmHg=82, PulseBpm=72,
                     TempF=Decimal("98.6"))
fails("an impossible pulse is rejected", 547, ma, "usp_Vitals_Save", EncounterId=encounter, PulseBpm=255)
fails("a correction without a reason is refused", 50006, ma, "usp_Vitals_Save",
      EncounterId=encounter, VitalsId=vitals, PulseBpm=74)
succeeds("a correction with a reason is saved", nurse, "usp_Vitals_Save", EncounterId=encounter,
         VitalsId=vitals, SystolicMmHg=128, DiastolicMmHg=82, PulseBpm=74, ChangeReason="Pulse retaken")
_, wrong = succeeds("a second set is recorded", ma, "usp_Vitals_Save", ("SavedVitalsId", "int"),
                    EncounterId=encounter, SystolicMmHg=182, DiastolicMmHg=110)
succeeds("it is marked entered in error", ma, "usp_Vitals_MarkError", VitalsId=wrong, Reason="Wrong patient")
mark = audit_mark()
fails("a correction cannot overwrite an entry marked in error", 50003, nurse, "usp_Vitals_Save",
      EncounterId=encounter, VitalsId=wrong, PulseBpm=75, ChangeReason="Pulse retaken")
report(not audit_since(mark), "the rejected correction creates no success audit")
sets, _ = succeeds("a Provider lists vitals", doctor, "usp_Vitals_List", PatientId=patient)
report({r["VitalsId"]: r["Status"] for r in sets[0]} == {vitals: "Active", wrong: "EnteredInError"},
       "the entry in error is still listed, with its status")

# --- Note, take-over, diagnoses, signature ----------------------------------------------------
denied_and_logged("another provider cannot write the note", cover, "usp_Note_Save",
                  EncounterId=encounter, NoteText="x")
fails("a take-over needs a real reason", 50006, cover, "usp_Encounter_TakeOver", EncounterId=encounter,
      Reason="sick", ExpectedProviderStaffUserId=doctor[1])
mark = audit_mark()
succeeds("a covering provider takes over", cover, "usp_Encounter_TakeOver",
         EncounterId=encounter, Reason="Covering, assigned provider is out", ExpectedProviderStaffUserId=doctor[1])
report(any(r["EventType"] == "EncounterTakeover" and r["Detail"] is None for r in audit_since(mark)),
       "the take-over is logged, without the typed reason in the audit detail")
report({r["p"] for r in query("SELECT ProviderStaffUserId AS p FROM clinical.Encounter FOR SYSTEM_TIME ALL "
                              "WHERE EncounterId = %s", [encounter])} == {doctor[1], cover[1]},
       "history still shows the original provider")
mark = audit_mark()
fails("a stale take-over is rejected", 50004, doctor, "usp_Encounter_TakeOver",
      EncounterId=encounter, Reason="Synthetic competing coverage", ExpectedProviderStaffUserId=doctor[1])
report(not audit_since(mark) and query(
    "SELECT ProviderStaffUserId FROM clinical.Encounter WHERE EncounterId = %s", [encounter],
)[0]["ProviderStaffUserId"] == cover[1], "stale take-over preserves the assignee and writes no success audit")
denied_and_logged("the original provider can no longer write it", doctor, "usp_Note_Save",
                  EncounterId=encounter, NoteText="x")

_, first = succeeds("the covering provider writes the note", cover, "usp_Note_Save", ("NewRowVer", "binary(8)"),
                    EncounterId=encounter, NoteText="Synthetic visit note.", PlanText="Recheck in 3 months.")
_, second = succeeds("and saves it again", cover, "usp_Note_Save", ("NewRowVer", "binary(8)"),
                     EncounterId=encounter, NoteText="Synthetic visit note, revised.",
                     PlanText="Recheck in 3 months.", RowVer=bytes(first))
fails("a stale note save is rejected", 50004, cover, "usp_Note_Save",
      EncounterId=encounter, NoteText="old", RowVer=bytes(first))
fails("signing a version that has since changed is rejected", 50004, cover, "usp_Encounter_Sign",
      EncounterId=encounter, NoteRowVer=bytes(first))

sets, _ = succeeds("a Provider searches diagnosis codes", doctor, "usp_DiagnosisCode_Search", Text="hypertension")
report("I10" in {r["Code"] for r in sets[0]}, "the code is found by description")
denied_and_logged("before signing, an unassigned provider cannot add codes", doctor, "usp_EncounterDiagnosis_Save",
                  EncounterId=encounter, DiagnosisCode="I10", Sequence=1)
succeeds("the assigned provider adds a code", cover, "usp_EncounterDiagnosis_Save",
         EncounterId=encounter, DiagnosisCode="E11.9", Sequence=1)
fails("a position can't be used twice", 50005, cover, "usp_EncounterDiagnosis_Save",
      EncounterId=encounter, DiagnosisCode="I10", Sequence=1)
succeeds("the wrong code is marked entered in error", cover, "usp_EncounterDiagnosis_MarkError",
         EncounterId=encounter, DiagnosisCode="E11.9", Reason="Wrong code selected")
succeeds("the right code takes its position", cover, "usp_EncounterDiagnosis_Save",
         EncounterId=encounter, DiagnosisCode="I10", Sequence=1)

succeeds("the covering provider signs", cover, "usp_Encounter_Sign", EncounterId=encounter, NoteRowVer=bytes(second))
fails("a signed note cannot be changed", 50005, cover, "usp_Note_Save",
      EncounterId=encounter, NoteText="changed", RowVer=bytes(second))
fails("a signed encounter cannot be taken over", 50005, doctor, "usp_Encounter_TakeOver",
      EncounterId=encounter, Reason="Trying after signature", ExpectedProviderStaffUserId=cover[1])
succeeds("another provider adds an addendum", doctor, "usp_Addendum_Add", ("NewAddendumId", "int"),
         EncounterId=encounter, AddendumText="Synthetic addendum.")
mark = audit_mark()
fails("adding a code to a signed visit requires a reason", 50006, doctor, "usp_EncounterDiagnosis_Save",
      EncounterId=encounter, DiagnosisCode="E11.9", Sequence=2)
report(not audit_since(mark), "a signed diagnosis add without a reason writes no success audit")
succeeds("any provider can add a missing signed-visit code with a reason", doctor, "usp_EncounterDiagnosis_Save",
         EncounterId=encounter, DiagnosisCode="E11.9", Sequence=2, ChangeReason="Synthetic code added")
mark = audit_mark()
fails("moving a signed diagnosis rejects a whitespace-only reason", 50006, doctor, "usp_EncounterDiagnosis_Save",
      EncounterId=encounter, DiagnosisCode="E11.9", Sequence=3, ChangeReason=" \t\n ")
report(not audit_since(mark) and query(
    "SELECT [Sequence] FROM clinical.EncounterDiagnosis WHERE EncounterId = %s AND DiagnosisCode = %s",
    [encounter, "E11.9"],
)[0]["Sequence"] == 2, "refused diagnosis move leaves the original position and writes no success audit")
mark = audit_mark()
succeeds("a signed diagnosis can move with a reason", doctor, "usp_EncounterDiagnosis_Save",
         EncounterId=encounter, DiagnosisCode="E11.9", Sequence=3, ChangeReason="Synthetic position corrected")
report(any(r["EventType"] == "Update" and r["ObjectType"] == "EncounterDiagnosis" and r["Detail"] is None
           for r in audit_since(mark)), "signed diagnosis move audit omits the reason text")
fails("vitals cannot be added after signing", 50005, ma, "usp_Vitals_Save", EncounterId=encounter, PulseBpm=70)
sets, _ = succeeds("a Nurse reads the note", nurse, "usp_Note_Get", EncounterId=encounter)
report(len(sets) == 3 and sets[0][0]["NoteText"] == "Synthetic visit note, revised."
       and len(sets[1]) == 1 and len(sets[2]) == 2, "note, addendum and diagnoses come back")
fails("an MA cannot read the note", 229, ma, "usp_Note_Get", EncounterId=encounter)

# --- Medications, allergies, problems ---------------------------------------------------------
drug = dict(PatientId=patient, DrugName="Lisinopril", DoseUnit="mg", Route="Oral", Frequency="once daily")
_, medication = succeeds("a Nurse adds a medication", nurse, "usp_Medication_Save", ("SavedMedicationId", "int"),
                         DoseAmount=Decimal("10"), **drug)
sets, _ = succeeds("a Provider lists medications", doctor, "usp_Medication_List", PatientId=patient)
version = bytes(sets[0][0]["RowVer"])
fails("a dose change without a reason is refused", 50006, doctor, "usp_Medication_Save",
      MedicationId=medication, DoseAmount=Decimal("20"), RowVer=version, **drug)
succeeds("a dose change with a reason is saved", doctor, "usp_Medication_Save", MedicationId=medication,
         DoseAmount=Decimal("20"), RowVer=version, ChangeReason="Blood pressure above goal", **drug)
fails("a stale dose change is rejected", 50004, nurse, "usp_Medication_Save", MedicationId=medication,
      DoseAmount=Decimal("5"), RowVer=version, ChangeReason="Out of date", **drug)
sets, _ = succeeds("an MA reads the dose history", ma, "usp_Medication_History", MedicationId=medication)
report([(int(r["DoseAmount"]), r["ChangedBy"]) for r in sets[0]] == [(10, "Jolene Beck"), (20, "Maren Whitcomb")],
       "history shows each dose and who set it")
fails("an MA cannot change a medication", 229, ma, "usp_Medication_Save", DoseAmount=Decimal("1"), **drug)

allergy = dict(PatientId=patient, Allergen="Penicillin", AllergenType="Drug", Reaction="Hives", Severity="Moderate")
succeeds("a Nurse records an allergy", nurse, "usp_Allergy_Save", ("SavedAllergyId", "int"), **allergy)
fails("a duplicate active allergy is refused", 50005, nurse, "usp_Allergy_Save", **allergy)
fails("an allergy without a reaction is refused", 50006, nurse, "usp_Allergy_Save",
      **dict(allergy, Allergen="Latex", Reaction=" "))
succeeds("a Nurse stamps the list reviewed", nurse, "usp_ListReview_Add",
         PatientId=patient, ListType="Allergy", EncounterId=encounter)
sets, _ = succeeds("an MA reads allergies", ma, "usp_Allergy_List", PatientId=patient)
report(len(sets[0]) == 1 and sets[1][0]["ReviewedBy"] == "Jolene Beck", "the review stamp shows the nurse")

_, problem = succeeds("a Provider adds a problem", doctor, "usp_Problem_Save", ("SavedProblemId", "int"),
                      PatientId=patient, DiagnosisCode="I10", OnsetDate=date(2024, 3, 1))
fails("a Nurse cannot change problems", 229, nurse, "usp_Problem_Save", PatientId=patient, DiagnosisCode="I10")
sets, _ = succeeds("a Nurse reads problems", nurse, "usp_Problem_List", PatientId=patient)
version = bytes(sets[0][0]["RowVer"])
resolve = dict(PatientId=patient, ProblemId=problem, DiagnosisCode="I10", OnsetDate=date(2024, 3, 1), Status="Resolved")
succeeds("a Provider resolves it", doctor, "usp_Problem_Save", RowVer=version, **resolve)
fails("a stale problem save is rejected", 50004, doctor, "usp_Problem_Save", RowVer=version, **resolve)

# --- Summary, rooming view --------------------------------------------------------------------
sets, _ = succeeds("a Provider opens the patient summary", doctor, "usp_Patient_GetSummary", PatientId=patient)
if len(sets) == 9:
    report(sets[1] == [], "a resolved problem has left the active list")
    report(int(sets[2][0]["DoseAmount"]) == 20, "the summary shows the current dose")
    report(sets[5][0]["VitalsId"] == vitals, "latest vitals skip the entry in error")
    report(sets[6][0]["SignedBy"] == "Daniel Okafor" and len(sets[7]) == 1, "last signed note and addendum")
    report({r["DiagnosisCode"] for r in sets[8]} == {"I10", "E11.9"}, "active diagnoses of that visit")
else:
    report(False, "the summary returns nine result sets", str(len(sets)))
fails("an MA cannot open the provider summary", 229, ma, "usp_Patient_GetSummary", PatientId=patient)
sets, _ = succeeds("an MA opens the rooming view", ma, "usp_Patient_GetRoomingView", PatientId=patient)
report(len(sets) == 6 and sets[5][0]["PlanText"] == "Recheck in 3 months." and "NoteText" not in sets[5][0],
       "the rooming view shows the last plan but not the note")

# --- Break-glass ------------------------------------------------------------------------------
fails("Front Desk has no break-glass", 229, desk, "usp_BreakGlass_Start", PatientId=patient, Reason="x" * 20)
fails("break-glass needs a real reason", 50006, ma, "usp_BreakGlass_Start", PatientId=patient, Reason="urgent")
_, grant = succeeds("an MA starts break-glass", ma, "usp_BreakGlass_Start", ("BreakGlassId", "bigint"),
                    PatientId=patient, Reason="Synthetic emergency, provider unavailable")
sets, _ = succeeds("and reads the full chart", ma, "usp_BreakGlass_GetChart", PatientId=patient, BreakGlassId=grant)
report(len(sets) == 9 and sets[5][0]["NoteText"] == "Synthetic visit note, revised.", "the chart includes the note")
denied_and_logged("the grant does not open another patient", ma, "usp_BreakGlass_GetChart",
                  PatientId=other, BreakGlassId=grant)
denied_and_logged("another user cannot use the grant", nurse, "usp_BreakGlass_GetChart",
                  PatientId=patient, BreakGlassId=grant)
expired = query("INSERT audit.BreakGlassAccess (StaffUserId, PatientId, Reason, StartedAtUtc, ExpiresAtUtc) "
                "OUTPUT inserted.BreakGlassId AS id VALUES (%s, %s, N'Synthetic expired grant', "
                "DATEADD(hour, -5, SYSUTCDATETIME()), DATEADD(hour, -1, SYSUTCDATETIME()))", [ma[1], patient])[0]["id"]
denied_and_logged("an expired grant is refused", ma, "usp_BreakGlass_GetChart", PatientId=patient, BreakGlassId=expired)

# --- A caller cannot arrange to roll audit rows back ------------------------------------------
def with_implicit_transactions(statement, params):
    """Run a call the way someone trying to erase its audit row would, then roll back."""
    error = ""
    with connections["rt_ma"].cursor() as cursor:
        try:
            cursor.execute(f"SET NOCOUNT ON; SET IMPLICIT_TRANSACTIONS ON; {statement}", params)
            while cursor.nextset():
                pass
        except DatabaseError as raised:
            error = str(raised)
    with connections["rt_ma"].cursor() as cursor:
        cursor.execute("IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; SET IMPLICIT_TRANSACTIONS OFF;")
    return error


mark = audit_mark()
error = with_implicit_transactions(
    "EXEC api.usp_Patient_Search @ActingUserId = %s, @LastNamePrefix = N'zz';", [-1])
report("(50001)" in error and any(r["EventType"] == "AccessDenied" for r in audit_since(mark)),
       "with implicit transactions on, a denial row survives the caller's rollback", error[-200:])
mark = audit_mark()
error = with_implicit_transactions(
    "EXEC api.usp_Patient_Get @ActingUserId = %s, @PatientId = %s;", [ma[1], patient])
report(error == "" and any(r["EventType"] == "View" and r["PatientId"] == patient for r in audit_since(mark)),
       "and so does the row for a chart view", error[-200:])

# --- Reports ----------------------------------------------------------------------------------
sysadmin = ("rt_sysadmin", staff("itcontract"))
zone = "Eastern Standard Time"
today = query(f"SELECT CONVERT(date, SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE '{zone}') AS d")[0]["d"]

# A new patient with hypertension and no visit yet.
subject_last = "Zr" + "".join(random.choices(string.ascii_lowercase, k=10))
_, subject = succeeds("a report test patient is registered", desk, "usp_Patient_Register", ("NewPatientId", "int"),
                      **dict(new_patient, LastName=subject_last, DateOfBirth=date(1950, 5, 5),
                             Phone="000" + "".join(random.choices(string.digits, k=7)),
                             OverrideReason="Synthetic report test patient"))  # earlier runs look alike
report(subject is not None, "the report test patient was created")
succeeds("with a hypertension problem", doctor, "usp_Problem_Save", ("SavedProblemId", "int"),
         PatientId=subject, DiagnosisCode="I10", OnsetDate=date(2020, 1, 1))


def has(sets, patient_id):
    return any(row["PatientId"] == patient_id for row in sets[0])


mark = audit_mark()
sets, _ = succeeds("RPT-1 runs for a Nurse", nurse, "rpt.usp_FollowUpDue", DiagnosisCode="I10")
report(has(sets, subject) and {r["DiagnosisCode"] for r in sets[0]} == {"I10"},
       "RPT-1 lists a chronic patient who has never visited, filtered by problem")
logged = audit_since(mark)[-1]
report(logged["EventType"] == "ReportRun" and logged["ObjectType"] == "RPT-1"
       and subject_last not in str(logged["Detail"]), "the run is logged with its filters only")
fails("Billing cannot run RPT-1", 229, billing, "rpt.usp_FollowUpDue")

_, visit = succeeds("the report patient checks in", desk, "usp_Encounter_CheckIn", ("NewEncounterId", "int"),
                    PatientId=subject, ProviderStaffUserId=doctor[1])
sets, _ = succeeds("RPT-1 after the visit", doctor, "rpt.usp_FollowUpDue", DiagnosisCode="I10")
report(not has(sets, subject), "a recent visit removes the patient from RPT-1")

_, reading = succeeds("a high reading is taken", ma, "usp_Vitals_Save", ("SavedVitalsId", "int"),
                      EncounterId=visit, SystolicMmHg=162, DiastolicMmHg=101)
sets, _ = succeeds("RPT-2 runs for a Provider", doctor, "rpt.usp_BloodPressureAboveGoal")
report(has(sets, subject) and all(r["SystolicMmHg"] > 140 or r["DiastolicMmHg"] > 90 for r in sets[0]),
       "RPT-2 lists only readings above the default goal")
sets, _ = succeeds("RPT-2 with a higher goal", nurse, "rpt.usp_BloodPressureAboveGoal",
                   GoalSystolic=170, GoalDiastolic=110)
report(not has(sets, subject), "the goal filter applies")
succeeds("the reading is marked in error", ma, "usp_Vitals_MarkError", VitalsId=reading, Reason="Cuff misplaced")
sets, _ = succeeds("RPT-2 after the correction", doctor, "rpt.usp_BloodPressureAboveGoal")
report(not has(sets, subject), "a reading in error is ignored by RPT-2")

sets, _ = succeeds("RPT-3 runs for Billing", billing, "rpt.usp_BillingEncounters")
mine = [r for r in sets[0] if r["EncounterId"] == encounter]
report(len(mine) == 1 and mine[0]["PrimaryMemberId"] == "SYN000001" and mine[0]["IsSigned"]
       and mine[0]["DiagnosisCodes"] == "I10, E11.9", "RPT-3 shows insurance, codes and signed status",
       str(mine))
report(bool(sets[0]) and not {"NoteText", "PlanText", "SystolicMmHg", "ChiefComplaint"} & set(sets[0][0]),
       "RPT-3 carries no notes or vitals")
fails("a Provider cannot run RPT-3", 229, doctor, "rpt.usp_BillingEncounters")
fails("RPT-3 refuses a backwards date range", 50006, billing, "rpt.usp_BillingEncounters",
      FromDate=date(2026, 2, 1), ToDate=date(2026, 1, 1))

_, signable = succeeds("a note is written on the report visit", doctor, "usp_Note_Save", ("NewRowVer", "binary(8)"),
                       EncounterId=visit, NoteText="Synthetic report visit.")
succeeds("and signed without codes", doctor, "usp_Encounter_Sign", EncounterId=visit, NoteRowVer=bytes(signable))
sets, _ = succeeds("RPT-4 runs for Billing", billing, "rpt.usp_EncountersMissingCodes")
report(any(r["EncounterId"] == visit for r in sets[0]), "RPT-4 finds the visit missing codes")
succeeds("a code is added", doctor, "usp_EncounterDiagnosis_Save",
         EncounterId=visit, DiagnosisCode="I10", Sequence=1, ChangeReason="Synthetic missing code")
sets, _ = succeeds("RPT-4 runs for a Provider", doctor, "rpt.usp_EncountersMissingCodes")
report(not any(r["EncounterId"] == visit for r in sets[0]), "the coded visit leaves RPT-4")

sets, _ = succeeds("RPT-5 runs for the Practice Manager", manager, "rpt.usp_VisitVolume",
                   FromMonth=date(2024, 12, 1), ToMonth=today)
total = query("SELECT COUNT(*) AS n FROM clinical.Encounter WHERE Status <> 'Cancelled'")[0]["n"]
report(sum(r["Visits"] for r in sets[0]) == total
       and all(r["Visits"] == r["NewPatientVisits"] + r["EstablishedPatientVisits"] for r in sets[0]),
       "RPT-5 totals match the encounters, split into new and established")
report(not {"PatientId", "FirstName", "LastName", "DateOfBirth"} & set(sets[0][0]), "RPT-5 has no patient identifiers")

sets, _ = succeeds("RPT-6 runs for the Practice Manager", manager, "rpt.usp_AccessByPatient", PatientId=patient)
report(any(r["BreakGlassReason"] == "Synthetic emergency, provider unavailable" and r["Username"] == "tsalas"
           for r in sets[0]) and any(r["Outcome"] == "Denied" for r in sets[0]),
       "RPT-6 shows who looked, the break-glass reason and denials")
fails("a Nurse cannot run RPT-6", 229, nurse, "rpt.usp_AccessByPatient", PatientId=patient)

# Fixed times: Sunday 29 Nov 2026 and Monday 30 Nov 2026, both 10:00 at the practice.
for stamp in ("2026-11-29T15:00:00", "2026-11-30T15:00:00"):
    query("INSERT audit.AuditEvent (OccurredAtUtc, StaffUserId, Username, RoleCode, EventType, PatientId, Outcome) "
          "VALUES (%s, %s, N'tsalas', 'MedicalAssistant', 'View', %s, 'Success')", [stamp, ma[1], subject])
sets, _ = succeeds("RPT-7 runs for fixed dates", manager, "rpt.usp_AccessByUser", StaffUserId=ma[1],
                   FromDate=date(2026, 11, 29), ToDate=date(2026, 11, 30))
mine = [r for r in sets[0] if r["PatientId"] == subject]
report(len(mine) == 1 and mine[0]["Views"] == 2 and mine[0]["AfterHoursActions"] == 1,
       "RPT-7 flags the weekend view and not the weekday one", str(mine))
sets, _ = succeeds("RPT-7 for recent activity", manager, "rpt.usp_AccessByUser", StaffUserId=ma[1])
report(any(r["PatientId"] == patient and r["BreakGlassUses"] >= 1 for r in sets[0]), "RPT-7 counts break-glass uses")

attempted = "nosuch_" + "".join(random.choices(string.ascii_lowercase, k=6))
execute("default", "audit.usp_LogSecurityEvent", EventType="SignInFailed", Outcome="Failure", Username=attempted)
sets, _ = succeeds("RPT-8 runs for the Practice Manager", manager, "rpt.usp_SecurityEvents")
report(any(r["Username"] == attempted for r in sets[0])
       and any(r["EventType"] == "BreakGlass" and r["PatientId"] and r["BreakGlassReason"] for r in sets[0]),
       "RPT-8 shows failed sign-ins and break-glass with the patient")
sets, _ = succeeds("RPT-8 runs for the System Admin", sysadmin, "rpt.usp_SecurityEvents")
report(bool(sets[0]) and all(r["PatientId"] is None and r["PatientName"] is None and r["BreakGlassReason"] is None
                             and (r["ObjectId"] is None or r["ObjectType"] == "StaffUser") for r in sets[0]),
       "the System Admin sees no patient identifiers")
sets, _ = succeeds("RPT-8 filtered by type", sysadmin, "rpt.usp_SecurityEvents", EventType="SignInFailed")
report({r["EventType"] for r in sets[0]} == {"SignInFailed"}, "the type filter applies")

query("INSERT clinical.Amendment (PatientId, RequestedOn, RequestedBy, TargetDescription, AmendmentText, Decision, "
      "RecordedByStaffUserId) VALUES (%s, '20261201', N'Patient', N'Visit note', N'Synthetic correction', 'Accepted', %s)",
      [patient, doctor[1]])
mark = audit_mark()
sets, _ = succeeds("RPT-9 runs for the Practice Manager", manager, "rpt.usp_PatientExport", PatientId=patient)
report(len(sets) == 10 and len(sets[3]) >= 2 and any(r["NoteText"] for r in sets[5]) and len(sets[6]) == 1
       and any(r["Status"] == "EnteredInError" for r in sets[8]) and len(sets[9]) == 1,
       "the export holds history, notes, addenda, corrections and amendments")
report(any(r["EventType"] == "Export" and r["PatientId"] == patient for r in audit_since(mark)), "the export is logged")
succeeds("RPT-9 runs for a Provider", doctor, "rpt.usp_PatientExport", PatientId=patient)
fails("a Nurse cannot export a record", 229, nurse, "rpt.usp_PatientExport", PatientId=patient)

# --- Coverage ---------------------------------------------------------------------------------
every = {r["name"] for r in query("SELECT SCHEMA_NAME(schema_id) + '.' + name AS name FROM sys.procedures "
                                  "WHERE schema_id IN (SCHEMA_ID('api'), SCHEMA_ID('rpt'))")}
report(every == exercised, f"all {len(every)} api and rpt procedures were exercised",
       f"missing {sorted(every - exercised)}")
sys.exit(1 if failures else 0)
