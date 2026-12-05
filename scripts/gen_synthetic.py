"""Write database/61_seed_synthetic.sql: invented patients and visits (NFR-16).

Every name, address, number and note is made up. A fixed seed and a fixed "today" make the output
identical on every run. Phone numbers use the 555-0100 to 555-0199 range reserved for fiction,
postal codes are unassigned 000xx values, and the towns don't exist.

    .venv/bin/python scripts/gen_synthetic.py
"""
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

from faker import Faker

SEED = 8503
TODAY = date(2026, 12, 1)          # the data set's "today"; visits run up to this date
FIRST_DAY = date(2024, 12, 1)
PATIENTS = 1000
ENCOUNTERS = 5000
OPEN_TODAY = 15                    # visits left in progress on TODAY
CHUNK = 500
OUTPUT = Path(__file__).resolve().parent.parent / "database" / "61_seed_synthetic.sql"

rng = random.Random(SEED)
fake = Faker("en_US")
fake.seed_instance(SEED)

PROVIDERS = ["mwhitcomb", "dokafor", "pnair"]
DESK = ["rfontaine", "ghale"]
ASSISTANTS = ["tsalas", "kbrandt", "alund"]
NURSE = "jbeck"
TOWNS = [("Hollow Pine", "NY", "00001"), ("Cedar Hollow", "NY", "00002"), ("Birch Run", "NY", "00003"),
         ("Maple Fork", "NY", "00004"), ("Stony Ford", "NY", "00005"), ("Elk Meadow", "PA", "00006")]
AREA_CODES = ["607", "585", "716", "315", "518", "914", "212", "646",
              "718", "917", "347", "929", "845", "631", "516", "838"]

# code: (probability under 45, probability 45 and over, minimum age)
CHRONIC = {
    "I10": (0.08, 0.40, 18), "E11.9": (0.03, 0.17, 18), "E78.5": (0.04, 0.26, 18),
    "E03.9": (0.05, 0.10, 18), "J45.909": (0.09, 0.07, 5), "J44.9": (0.00, 0.07, 45),
    "K21.9": (0.07, 0.15, 18), "F41.1": (0.12, 0.08, 12), "F32.A": (0.09, 0.08, 14),
    "I48.91": (0.00, 0.05, 60), "M17.9": (0.00, 0.12, 50),
}
TREATMENT = {
    "I10": ("Lisinopril", 10, "mg", "Oral", "once daily"),
    "E11.9": ("Metformin", 500, "mg", "Oral", "twice daily"),
    "E78.5": ("Atorvastatin", 20, "mg", "Oral", "once daily at bedtime"),
    "E03.9": ("Levothyroxine", 75, "mcg", "Oral", "once daily"),
    "J45.909": ("Albuterol HFA", 2, "puff", "Inhaled", "every 6 hours as needed"),
    "J44.9": ("Tiotropium", 2, "puff", "Inhaled", "once daily"),
    "K21.9": ("Omeprazole", 20, "mg", "Oral", "once daily"),
    "F41.1": ("Sertraline", 50, "mg", "Oral", "once daily"),
    "F32.A": ("Escitalopram", 10, "mg", "Oral", "once daily"),
    "I48.91": ("Apixaban", 5, "mg", "Oral", "twice daily"),
    "M17.9": ("Meloxicam", 15, "mg", "Oral", "once daily"),
}
ACUTE = [("J06.9", "Cold symptoms"), ("J02.9", "Sore throat"), ("J01.90", "Sinus pressure"),
         ("J20.9", "Cough and chest congestion"), ("M54.50", "Low back pain"), ("M25.561", "Right knee pain"),
         ("N39.0", "Painful urination"), ("L30.9", "Skin rash"), ("R51.9", "Headache"),
         ("R10.9", "Abdominal pain"), ("R53.83", "Fatigue"), ("G47.00", "Trouble sleeping"),
         ("Z00.00", "Annual physical"), ("Z23", "Immunization")]
ALLERGENS = [("Penicillin", "Drug"), ("Sulfa drugs", "Drug"), ("Codeine", "Drug"), ("Ibuprofen", "Drug"),
             ("Peanuts", "Food"), ("Shellfish", "Food"), ("Latex", "Other"), ("Pollen", "Environmental")]
REACTIONS = ["Hives", "Rash", "Swelling", "Nausea", "Wheezing", "Anaphylaxis"]


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, datetime):
        return f"'{value:%Y-%m-%dT%H:%M:%S}'"
    if isinstance(value, date):
        return f"'{value:%Y%m%d}'"
    return "N'" + str(value).replace("'", "''") + "'"


def inserts(table, columns, rows, staff_columns=(), joins="", select_overrides=None, identity=False):
    """INSERT in chunks. Columns in staff_columns hold usernames and are turned into staff IDs.
    select_overrides maps a column to the SQL that produces it from the row."""
    overrides = dict(select_overrides or {})
    out = []
    if identity:
        out.append(f"SET IDENTITY_INSERT {table} ON;")
    staff_joins = []
    for number, column in enumerate(staff_columns):
        overrides[column] = f"s{number}.id"
        staff_joins.append(f"LEFT JOIN #staff AS s{number} ON s{number}.username = v.[{column}]")
    names = ", ".join(f"[{c}]" for c in columns)
    selected = ", ".join(overrides.get(c, f"v.[{c}]") for c in columns)
    for start in range(0, len(rows), CHUNK):
        values = ",\n".join("(" + ", ".join(literal(v) for v in row) + ")" for row in rows[start:start + CHUNK])
        out.append(f"INSERT {table} ({names})\nSELECT {selected}\nFROM (VALUES\n{values}\n) AS v ({names})")
        out.append("\n".join(staff_joins + ([joins] if joins else [])) + ";")
    if identity:
        out.append(f"SET IDENTITY_INSERT {table} OFF;")
    out.append("GO")
    return "\n".join(line for line in out if line)


def days_before(days):
    return TODAY - timedelta(days=days)


# --- Patients -------------------------------------------------------------------------------------
phones = [f"{area}55501{n:02d}" for area in AREA_CODES for n in range(100)]
rng.shuffle(phones)
patients, ages = [], {}
household = None
for pid in range(1, PATIENTS + 1):
    band = rng.random()
    age = rng.randint(0, 17) if band < 0.15 else rng.randint(18, 64) if band < 0.75 else rng.randint(65, 95)
    sex = "U" if rng.random() < 0.005 else rng.choice("FM")
    first = fake.first_name_female() if sex == "F" else fake.first_name_male()
    middle = (fake.first_name_female() if sex == "F" else fake.first_name_male()) if rng.random() < 0.3 else None
    if household and rng.random() < 0.5:   # a relative: same surname, address and phone
        last, street, town, phone = household
        household = None
    else:
        last = fake.last_name()
        street = f"{fake.building_number()} {fake.street_name()}"
        town = rng.choice(TOWNS)
        phone = phones.pop()
        household = (last, street, town, phone) if rng.random() < 0.25 else None
    born = days_before(age * 365 + rng.randint(1, 364))
    ages[pid] = age
    patients.append((pid, f"HP{pid:07d}", first, middle, last, born, sex, street, town[0], town[1], town[2],
                     phone, rng.choice(DESK)))

# --- Insurance ------------------------------------------------------------------------------------
insurance = []
for pid in range(1, PATIENTS + 1):
    if rng.random() < 0.05:
        continue
    if ages[pid] >= 65 and rng.random() < 0.85:
        payer = "Sample Medicare Plan"
    else:
        payer = rng.choice(["Sample Blue Ridge Health", "Sample Lakeside Mutual", "Sample Northfield Insurance",
                            "Sample Medicaid Managed Care", "Self-pay"])
    relation = "Child" if ages[pid] < 18 else "Self"
    effective = days_before(rng.randint(60, 1400))
    insurance.append((pid, payer, f"SYN{len(insurance) + 1:09d}", relation, 1, effective, rng.choice(DESK)))
    if rng.random() < 0.12 and payer == "Sample Medicare Plan":
        insurance.append((pid, "Sample Lakeside Mutual", f"SYN{len(insurance) + 1:09d}", relation, 2,
                          effective, rng.choice(DESK)))

# --- Problems, medications, allergies, reviews ----------------------------------------------------
chronic, problems, medications, allergies, reviews = {}, [], [], [], []
for pid in range(1, PATIENTS + 1):
    age = ages[pid]
    mine = [code for code, (young, older, minimum) in CHRONIC.items()
            if age >= minimum and rng.random() < (older if age >= 45 else young)]
    chronic[pid] = mine
    for code in mine:
        provider = rng.choice(PROVIDERS)
        onset = days_before(rng.randint(200, min(3600, max(201, age * 365))))
        problems.append((pid, code, onset, None, "Active", provider))
        if rng.random() < 0.85:
            drug, dose, unit, route, frequency = TREATMENT[code]
            stopped = rng.random() < 0.05
            medications.append((len(medications) + 1, pid, drug, dose, unit, route, frequency, onset,
                                days_before(rng.randint(1, 150)) if stopped else None,
                                "Discontinued" if stopped else "Active", provider, provider))
    if rng.random() < 0.10:                # an old problem that has since resolved
        start = days_before(rng.randint(300, 900))
        problems.append((pid, rng.choice(["M54.50", "D64.9", "E55.9"]), start,
                         start + timedelta(days=rng.randint(30, 200)), "Resolved", rng.choice(PROVIDERS)))
    count = 2 if rng.random() < 0.04 else 1 if rng.random() < 0.18 else 0
    for allergen, kind in rng.sample(ALLERGENS, count):
        severity = rng.choices(["Mild", "Moderate", "Severe"], weights=[5, 4, 1])[0]
        allergies.append((pid, allergen, kind, rng.choice(REACTIONS), severity, NURSE))
    if rng.random() < 0.6:
        stamp = datetime.combine(days_before(rng.randint(1, 360)), time(15, rng.randint(0, 59)))
        reviews.extend([(pid, "Medication", stamp, NURSE), (pid, "Allergy", stamp, NURSE)])

# --- Visits ---------------------------------------------------------------------------------------
weekdays = [FIRST_DAY + timedelta(days=n) for n in range((TODAY - FIRST_DAY).days)]
weekdays = [d for d in weekdays if d.weekday() < 5]
weights = [1 + 1.5 * len(chronic[pid]) for pid in range(1, PATIENTS + 1)]
usual = {pid: rng.choice(PROVIDERS) for pid in range(1, PATIENTS + 1)}
visits = []
for pid in rng.choices(range(1, PATIENTS + 1), weights=weights, k=ENCOUNTERS - OPEN_TODAY):
    visits.append((datetime.combine(rng.choice(weekdays), time(rng.randint(13, 20), rng.randint(0, 59))), pid, False))
for pid in rng.sample(range(1, PATIENTS + 1), OPEN_TODAY):
    visits.append((datetime.combine(TODAY, time(rng.randint(13, 15), rng.randint(0, 59))), pid, True))
visits.sort()

encounters, notes, vitals, diagnoses = [], [], [], []
for eid, (when, pid, open_today) in enumerate(visits, start=1):
    provider = usual[pid] if rng.random() < 0.7 else rng.choice(PROVIDERS)
    if chronic[pid] and rng.random() < 0.65:
        codes = rng.sample(chronic[pid], min(len(chronic[pid]), rng.randint(1, 3)))
        reason = "Chronic condition follow-up"
    else:
        code, reason = rng.choice(ACUTE)
        codes = [code]
    if open_today:
        status = rng.choice(["CheckedIn", "Roomed", "InProgress"])
    else:
        status = "Cancelled" if rng.random() < 0.02 else "Signed"
    signed_at = when + timedelta(minutes=rng.randint(25, 180)) if status == "Signed" else None
    encounters.append((eid, pid, provider, when, rng.choice(DESK), status,
                       None if status == "CheckedIn" else reason, signed_at,
                       provider if status == "Signed" else None, provider))
    if status in ("Signed", "InProgress"):
        notes.append((eid, f"Synthetic note. Seen for: {reason.lower()}. History reviewed and examination completed.",
                      f"{reason}. Stable unless noted." if status == "Signed" else None,
                      rng.choice(["Continue current treatment. Return in 6 months.",
                                  "Supportive care. Return if symptoms persist.",
                                  "Recheck in 3 months with home readings.",
                                  "Routine follow-up in 1 year."]) if status == "Signed" else None,
                      provider))
    if status in ("Signed", "InProgress", "Roomed") and rng.random() < 0.96:
        age, hypertensive = ages[pid], "I10" in chronic[pid]
        systolic = int(rng.gauss(139 if hypertensive else 117, 13 if hypertensive else 9))
        systolic = max(85, min(210, systolic))
        diastolic = max(45, min(systolic - 20, int(systolic * 0.62 + rng.gauss(0, 5))))
        if age < 13:
            weight, height = 20 + age * 7 + rng.uniform(-5, 5), 24 + age * 2.8 + rng.uniform(-2, 2)
        else:
            weight, height = rng.uniform(105, 260), rng.uniform(60, 75)
        assistant = rng.choice(ASSISTANTS)
        vitals.append((eid, when + timedelta(minutes=rng.randint(5, 15)), systolic, diastolic, rng.randint(58, 98),
                       round(rng.uniform(97.2, 99.1), 1), round(weight, 1), round(height, 1), rng.randint(94, 100),
                       assistant, assistant))
    # A few signed visits are left without codes, so the "missing codes" report has something to find.
    if status == "Signed" and rng.random() >= 0.03:
        for position, code in enumerate(codes, start=1):
            diagnoses.append((eid, code, position, provider))

# --- Output ---------------------------------------------------------------------------------------
parts = [
    "-- GENERATED by scripts/gen_synthetic.py. Do not edit by hand.\n"
    "-- Invented data only. Run as deploy, after 60_seed_reference. Loads only into an empty patient table.\n"
    "-- Rows are inserted directly, so they have no audit entries, and history timestamps are the load time.\n"
    "SET NOCOUNT ON;\nSET XACT_ABORT ON;\nGO\n"
    "IF EXISTS (SELECT 1 FROM clinical.Patient)\nBEGIN\n"
    "    PRINT 'Patients already present; synthetic data not loaded.';\n    SET NOEXEC ON;\nEND;\nGO\n"
    "BEGIN TRANSACTION;\n"
    "CREATE TABLE #staff (username nvarchar(150) COLLATE DATABASE_DEFAULT PRIMARY KEY, id int NOT NULL);\n"
    "INSERT #staff SELECT username, id FROM web.StaffUser;\nGO",
    inserts("clinical.Patient",
            ["PatientId", "MRN", "FirstName", "MiddleName", "LastName", "DateOfBirth", "SexAtBirth",
             "AddressLine1", "City", "StateCode", "PostalCode", "Phone", "ModifiedByStaffUserId"],
            patients, staff_columns=["ModifiedByStaffUserId"], identity=True),
    f"ALTER SEQUENCE clinical.seq_MRN RESTART WITH {PATIENTS + 1};\nGO",
    inserts("clinical.PatientInsurance",
            ["PatientId", "PayerId", "MemberId", "SubscriberRelationship", "CoverageRank", "EffectiveDate",
             "ModifiedByStaffUserId"],
            insurance, staff_columns=["ModifiedByStaffUserId"],
            joins="JOIN ref.Payer AS p ON p.PayerName = v.[PayerId]", select_overrides={"PayerId": "p.PayerId"}),
    inserts("clinical.Problem",
            ["PatientId", "DiagnosisCode", "OnsetDate", "ResolvedDate", "Status", "ModifiedByStaffUserId"],
            problems, staff_columns=["ModifiedByStaffUserId"]),
    inserts("clinical.Medication",
            ["MedicationId", "PatientId", "DrugName", "DoseAmount", "DoseUnit", "Route", "Frequency", "StartDate",
             "EndDate", "Status", "PrescriberStaffUserId", "ModifiedByStaffUserId"],
            medications, staff_columns=["PrescriberStaffUserId", "ModifiedByStaffUserId"],
            select_overrides={"EndDate": "CONVERT(date, v.[EndDate])"}, identity=True),
    inserts("clinical.Allergy",
            ["PatientId", "Allergen", "AllergenType", "Reaction", "Severity", "ModifiedByStaffUserId"],
            allergies, staff_columns=["ModifiedByStaffUserId"]),
    inserts("clinical.Encounter",
            ["EncounterId", "PatientId", "ProviderStaffUserId", "CheckInAt", "CheckedInByStaffUserId", "Status",
             "ChiefComplaint", "SignedAt", "SignedByStaffUserId", "ModifiedByStaffUserId"],
            encounters,
            staff_columns=["ProviderStaffUserId", "CheckedInByStaffUserId", "SignedByStaffUserId",
                           "ModifiedByStaffUserId"],
            select_overrides={"SignedAt": "CONVERT(datetime2(0), v.[SignedAt])"}, identity=True),
    inserts("clinical.EncounterNote",
            ["EncounterId", "NoteText", "Assessment", "PlanText", "ModifiedByStaffUserId"],
            notes, staff_columns=["ModifiedByStaffUserId"]),
    inserts("clinical.Vitals",
            ["EncounterId", "TakenAt", "SystolicMmHg", "DiastolicMmHg", "PulseBpm", "TempF", "WeightLb", "HeightIn",
             "SpO2Pct", "TakenByStaffUserId", "ModifiedByStaffUserId"],
            vitals, staff_columns=["TakenByStaffUserId", "ModifiedByStaffUserId"]),
    inserts("clinical.EncounterDiagnosis",
            ["EncounterId", "DiagnosisCode", "Sequence", "ModifiedByStaffUserId"],
            diagnoses, staff_columns=["ModifiedByStaffUserId"]),
    inserts("clinical.ListReview",
            ["PatientId", "ListType", "ReviewedAtUtc", "ReviewedByStaffUserId"],
            reviews, staff_columns=["ReviewedByStaffUserId"]),
    "COMMIT TRANSACTION;\nGO",
]

# Dose changes run after the load commits. Versions created inside one transaction share a start
# time, and the engine would hide them from history queries.
adjustable = [m for m in medications if m[2] in ("Lisinopril", "Metformin", "Atorvastatin") and m[9] == "Active"]
changes = ["-- Dose changes, so medication history has something to show (US-18).", "WAITFOR DELAY '00:00:00.050';"]
for row in rng.sample(adjustable, 60):
    medication_id, drug, dose, provider = row[0], row[2], row[3], row[11]
    changes.append(f"UPDATE clinical.Medication SET DoseAmount = {dose * 2}, ChangeReason = N'Dose increased: above goal',"
                   f" ModifiedByStaffUserId = (SELECT id FROM web.StaffUser WHERE username = N'{provider}')"
                   f" WHERE MedicationId = {medication_id};")
changes.append("GO")
parts.append("\n".join(changes))
parts.append("SET NOEXEC OFF;\nGO\n")

OUTPUT.write_text("\n".join(parts), encoding="utf-8")
print(f"wrote {OUTPUT.name}: {len(patients)} patients, {len(encounters)} encounters, {len(notes)} notes, "
      f"{len(vitals)} vitals, {len(diagnoses)} diagnoses, {len(problems)} problems, "
      f"{len(medications)} medications, {len(allergies)} allergies, {len(insurance)} insurance entries")
