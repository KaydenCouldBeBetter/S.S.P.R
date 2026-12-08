"""Verify US-19 with real MFA sessions, CSRF, and ledger evidence."""

from clinical_fixtures import Role, check, events, finish, open_list, patient, post, query, sign_in, staff

clerk = staff(Role.FRONT_DESK)
provider, provider_client = sign_in(Role.PROVIDER)
nurse, nurse_client = sign_in(Role.NURSE)
ma, ma_client = sign_in(Role.MEDICAL_ASSISTANT)
patient_id = patient(clerk)
url = open_list(provider_client, patient_id, "problems")
check(provider_client.get(url).status_code == 200, "Provider can open the problem list")
check(provider_client.post(url, {"action": "lookup", "term": "I10"}).status_code == 403, "diagnosis lookup requires CSRF")

lookup = post(provider_client, url, action="lookup", term="I10")
check(lookup.status_code == 200 and b'I10' in lookup.content and lookup.request["QUERY_STRING"] == "",
      "Provider looks up an active code using POST without a query string")
check(("Search", "Success", "DiagnosisCode", None, None, None) in events(provider),
      "diagnosis search audit contains no search text or patient data")

new_problem = {"action": "add", "diagnosis_code": "I10", "onset_date": "2025-01-01", "comment": "Synthetic problem"}
check(post(provider_client, url, **{**new_problem, "diagnosis_code": "Z9999999"}).status_code == 400,
      "unknown diagnosis code is refused")
check(post(provider_client, url, **new_problem).status_code == 302, "Provider adds a problem with an onset date")
problem_id, version = query("SELECT ProblemId, RowVer FROM clinical.Problem WHERE PatientId = %s", patient_id)[0]
check(("Create", "Success", "Problem", patient_id, problem_id, None) in events(provider),
      "problem create audit uses the saved ID")
initial = provider_client.get(url)
check(b"1 active problems" in initial.content and b"Synthetic problem" in initial.content, "new problem appears in the active list")
edit = post(provider_client, url, action="edit", record_id=problem_id)
check(edit.status_code == 200 and version.hex().encode() in edit.content, "problem edit carries the original row version")
check(post(provider_client, url, action="save_edit", record_id=problem_id,
           row_version=version.hex(), onset_date="2025-01-01", comment="Synthetic edit").status_code == 302,
      "Provider edits the problem comment")
resolve = {
    "action": "save_resolution", "record_id": problem_id, "row_version": version.hex(),
    "resolved_date": "2025-02-02", "change_reason": "Synthetic resolution",
}
check(post(provider_client, url, **resolve).status_code == 409, "stale resolution is refused")
version, = query("SELECT RowVer FROM clinical.Problem WHERE ProblemId = %s", problem_id)[0]
check(post(provider_client, url, **{**resolve, "row_version": version.hex(), "resolved_date": "2024-01-01"}).status_code == 400,
      "resolution before onset is refused")
check(post(provider_client, url, **{**resolve, "row_version": version.hex()}).status_code == 302,
      "Provider resolves the current version with a valid date")

for actor, client in ((nurse, nurse_client), (ma, ma_client)):
    read_url = open_list(client, patient_id, "problems")
    response = client.get(read_url)
    check(
        response.status_code == 200
        and b'aria-label="Active problems"' not in response.content
        and b'aria-label="Problem history"' in response.content
        and b"01/01/2025" in response.content and b"02/02/2025" in response.content
        and b"Synthetic resolution" in response.content and b"Find diagnosis" not in response.content,
        f"{actor.role_code} sees the resolved problem only in history and has no add control",
    )
    before = events(actor)
    check(post(client, read_url, **new_problem).status_code == 403
          and events(actor)[len(before):] == [("AccessDenied", "Denied", "Problem", None, None, None)],
          f"{actor.role_code} write is refused and audited without patient data")

check(events(provider).count(("Update", "Success", "Problem", patient_id, problem_id, None)) == 2
      and ("View", "Success", "Problem", patient_id, None, None) in events(nurse),
      "problem list reads, edit and resolution have the expected ledger events")
check(query("SELECT COUNT(*) FROM history.Problem WHERE ProblemId = %s AND Status = 'Active'", problem_id) == [(2,)],
      "SQL Server retains both prior active versions")
finish()
