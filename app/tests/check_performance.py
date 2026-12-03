"""Times patient search, the summary screens and the reports on the synthetic data (NFR-16, NFR-18).

Targets: screens under 2 seconds, reports under 5. Measured at the database call through each role's real sign-in, on this
machine; page rendering and a cloud database will add to it. Run through setup_local.sh db_lab2_test.
"""
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_performance writes audit rows and runs only with DB_NAME=db_lab2_test")

django.setup()

from django.db import connections  # noqa: E402

from accounts.models import StaffUser  # noqa: E402

LIMIT_MS = 2000
failures = 0


def rows(alias, sql, params=()):
    with connections[alias].cursor() as cursor:
        cursor.execute(sql, params)
        result = cursor.fetchall() if cursor.description else []
        while cursor.nextset():
            if cursor.description:
                cursor.fetchall()
        return result


def timed(label, alias, sql, argument_sets, limit=LIMIT_MS):
    global failures
    rows(alias, "SELECT 1")  # open the connection outside the timing
    times = []
    for arguments in argument_sets:
        start = time.perf_counter()
        rows(alias, sql, arguments)
        times.append((time.perf_counter() - start) * 1000)
    ok = max(times) < limit
    failures += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'} perf {label}: {len(times)} calls, "
          f"median {statistics.median(times):.0f} ms, slowest {max(times):.0f} ms (limit {limit})")


def staff(username):
    return StaffUser.objects.using("deploy").get(username=username).pk


counts = rows("deploy", "SELECT (SELECT COUNT(*) FROM clinical.Patient), (SELECT COUNT(*) FROM clinical.Encounter)")[0]
print(f"INFO perf data set: {counts[0]} patients, {counts[1]} encounters")

# A spread of ordinary patients plus those with the longest charts.
sample = rows("deploy", "SELECT TOP (30) PatientId, LastName, DateOfBirth FROM clinical.Patient "
                        "WHERE PatientId <= 1000 AND PatientId %% 33 = 0 ORDER BY PatientId")
busiest = [r[0] for r in rows("deploy", "SELECT TOP (10) PatientId FROM clinical.Encounter "
                                        "GROUP BY PatientId ORDER BY COUNT(*) DESC")]
everyone = [r[0] for r in sample] + busiest
desk, doctor, assistant = staff("rfontaine"), staff("mwhitcomb"), staff("tsalas")

timed("search by partial last name and birth date", "rt_frontdesk",
      "EXEC api.usp_Patient_Search @ActingUserId = %s, @LastNamePrefix = %s, @DateOfBirth = %s",
      [(desk, r[1][:3], r[2]) for r in sample])
timed("search by two letters only", "rt_frontdesk",
      "EXEC api.usp_Patient_Search @ActingUserId = %s, @LastNamePrefix = %s",
      [(desk, prefix) for prefix in ("Sm", "Ma", "Jo", "Br", "Wi")])
timed("patient summary", "rt_provider",
      "EXEC api.usp_Patient_GetSummary @ActingUserId = %s, @PatientId = %s", [(doctor, p) for p in everyone])
timed("rooming view", "rt_ma",
      "EXEC api.usp_Patient_GetRoomingView @ActingUserId = %s, @PatientId = %s", [(assistant, p) for p in everyone])

# Reports, with their widest allowed filters.
nurse, billing, manager = staff("jbeck"), staff("sivers"), staff("lmercer")
widest = {"from": "2024-12-01", "to": "2026-12-31"}
reports = [
    ("RPT-1 follow-up due", "rt_nurse", "EXEC rpt.usp_FollowUpDue @ActingUserId = %s", (nurse,)),
    ("RPT-2 blood pressure above goal", "rt_nurse", "EXEC rpt.usp_BloodPressureAboveGoal @ActingUserId = %s", (nurse,)),
    ("RPT-3 billing, three months", "rt_billing",
     "EXEC rpt.usp_BillingEncounters @ActingUserId = %s, @FromDate = '20260901', @ToDate = '20261201'", (billing,)),
    ("RPT-4 missing codes, two years", "rt_billing",
     "EXEC rpt.usp_EncountersMissingCodes @ActingUserId = %s, @FromDate = %s, @ToDate = %s",
     (billing, widest["from"], widest["to"])),
    ("RPT-5 visit volume, 25 months", "rt_manager",
     "EXEC rpt.usp_VisitVolume @ActingUserId = %s, @FromMonth = %s, @ToMonth = %s",
     (manager, widest["from"], widest["to"])),
    ("RPT-6 access by patient", "rt_manager",
     "EXEC rpt.usp_AccessByPatient @ActingUserId = %s, @PatientId = %s", (manager, busiest[0])),
    ("RPT-7 access by user", "rt_manager",
     "EXEC rpt.usp_AccessByUser @ActingUserId = %s, @StaffUserId = %s", (manager, doctor)),
    ("RPT-8 security events", "rt_manager", "EXEC rpt.usp_SecurityEvents @ActingUserId = %s", (manager,)),
    ("RPT-9 export of the longest chart", "rt_manager",
     "EXEC rpt.usp_PatientExport @ActingUserId = %s, @PatientId = %s", (manager, busiest[0])),
]
for label, alias, sql, arguments in reports:
    timed(label, alias, sql, [arguments] * 3, limit=5000)
sys.exit(1 if failures else 0)
