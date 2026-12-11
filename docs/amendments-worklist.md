# Amendments and Today worklist

The requirements record identifies US-21 as Should and US-27 as Could. The Dec 6 status log records Enke's requirements approval. Kayden selected an insert-only amendment with a final decision and restricted Today to MA, Nurse and Provider. Dated role acceptance remains open.

## US-21 · Patient-requested amendments

- Provider records a final decision in `api.usp_Amendment_Record` using the authenticated actor, patient, optional encounter, request date, requester, target, requested correction, decision, optional denial reason and optional client IP. It returns the new ID via `@NewAmendmentId OUTPUT`. The chart identifies the affected record in the target description. A linked visit shows the original note and the appended amendment together.
- SQL checks the role and rejects an outer transaction (50002), a missing patient or mismatched encounter (50003), and a future date or invalid request or decision fields (50006). A denied request requires one of the four grounds in §164.526(a)(2). The originator ground includes the exception when the individual provides a reasonable basis to believe the originator is no longer available. The accuracy ground applies when the record is accurate and complete. An accepted request has no denial reason. [45 CFR §164.526](https://www.law.cornell.edu/cfr/text/45/164.526)
- `api.usp_Amendment_List` takes actor, patient and optional client IP. Provider, Nurse and Practice Manager can read, consistent with the matrix and the existing Provider/Practice Manager export. Ordinary MA access excludes amendments. The existing authorized break-glass projection has its own contract. The list returns AmendmentId, EncounterId, RequestedOn, RequestedBy, TargetDescription, AmendmentText, Decision, DenialReason, RecordedAtUtc and RecordedBy, newest first.
- A successful insert writes Create/Amendment with the generated ID in the same transaction. The list writes View/AmendmentList with the patient before reading and commits before returning rows. Detail is NULL for both. A mismatch on a granted connection produces 50001 with a durable AccessDenied event. Unprivileged connections lack EXECUTE, so SQL Server refuses them with 229. A Django role refusal writes its own patient-free AccessDenied event.

## US-27 · Today

- `api.usp_Worklist_List` takes actor, optional MineOnly bit and optional client IP. Only MA, Nurse and Provider have EXECUTE. MineOnly uses the authenticated Provider ID and is denied for every other role, including Nurse and MA.
- SQL uses the same configured practice timezone and Eastern fallback as check-in. It returns PracticeDate in a one-row result even on empty days, then rows with PatientId (used internally for opening the chart), FirstName, MiddleName, LastName, DateOfBirth, Age, MRN, CheckInLocal, MinutesWaiting, Status, ProviderName and ReasonForVisit (the intake chief complaint; see `visit-reason-vitals-detail.md`). Waiting visits come first, with oldest check-in first within each group. Elapsed waiting is shown for CheckedIn visits. Signed visits stay visible and muted, and cancelled visits are excluded. Successful reads write View/Worklist with only the result count in Detail and commit before either result set is returned.
- Today opens a chart by POST into the existing session-scoped patient selection. Patient search remains the sign-in landing for the three clinical roles. The shared workspace navigation exposes Today to those roles.

## Follow-up scope

The fuller Wave C amendment design includes a request log, pending decisions and extensions, written notices, disagreement, rebuttal and handling of future disclosures. These workflows require separate design and implementation. The fixed decision and linked record are the scope of this slice.

## Manual acceptance · Kayden

1. As Provider, open a synthetic chart, select Visits, open a signed visit, and choose Record amendment. Enter the requester, request date, target and correction, then save as Accepted. Confirm the original note still shows its prior text, with the linked amendment below it showing the request date and requester.
2. As Provider, submit a Denied decision without a reason and confirm the form refuses it. Select a listed ground, save, and confirm the denial reason appears beside the request. As Nurse, open the same visit and confirm both entries are readable and the record action is absent. As MA, confirm the chart has no amendment action or content. As Practice Manager, verify the same entries through the existing patient export.
3. As MA and Nurse, open Today and confirm the queue shows today's waiting and signed visits, omits cancelled visits, and opens the correct chart. As Provider, switch to My patients and confirm the queue includes only assigned encounters. As Front Desk and Billing, confirm Today is absent from navigation and a direct visit to it is refused.
4. Verify the relevant Create, View and AccessDenied events under the respective staff actors. Check that amendment audit details omit request content and Today details contain only a count.

## Wave C references

- [PC1 · Today](https://www.figma.com/design/mIAbzxwNvFU7W0gejCm6fF?node-id=57-7) supplies the practice-date heading, refresh action, filter placement and queue table. The table includes the requested MRN and signed row treatment. The provider selector offers All providers and My patients. A separate status selector and arbitrary provider selection are outside this worklist contract.
- [PC19b · Record a request](https://www.figma.com/design/mIAbzxwNvFU7W0gejCm6fF?node-id=64-1078) and [PC19c · Decide](https://www.figma.com/design/mIAbzxwNvFU7W0gejCm6fF?node-id=64-1170) supply the stacked fields and final-decision controls. The form uses the existing requester and target text fields and records the requested change and any stated reason in the amendment text. The fixed denial grounds are shown in a select. Request tracking, decision deadlines and the Extend control belong to the follow-up workflow.
- [PC19d · Amendment in the record](https://www.figma.com/design/mIAbzxwNvFU7W0gejCm6fF?node-id=64-1301) supplies the linked amendment panel below the original note and the muted denied entry. Disagreement and rebuttal controls belong to the follow-up workflow.

## Implementation notes

| Area | What and why | Question Prof. Enke might ask |
|---|---|---|
| `database/35_api_amend_worklist.sql` | Appends amendment rows and audits both read projections. Result rows stay in temp tables until the audit commits. | What protects the original note? |
| `database/52_grants_amend_worklist.sql` and `database/tests/t10_permissions.sql` | Grant procedures by role and check the grants, direct table access and execution independently. | Why can the Practice Manager read amendments while the MA can only read Today? |
| `app/clinical/amendments.py` and `worklist.py` | Bind validated parameters through the role aliases and verify and drain the returned result sets. | Who chooses the Provider filter's staff ID? |
| `app/clinical/amendment_views.py`, `visit_views.py` and chart templates | Use server-side selection for the target, a single-use receipt for a save, and a separate panel for linked entries. | What happens if the user double-clicks Save? |
| `app/clinical/worklist_views.py` and `patients/worklist.html` | Render the restricted queue with a POST chart action, keeping patient identifiers out of the redirect URL. | What does a chart link reveal in browser history? |
| `app/tests/check_amendments_worklist.py` and `app/clinical/test_amendments_worklist.py` | Exercise actual SQL grants and ledger rows and check Django's service and HTTP contracts. | How do the tests distinguish SQL grant and actor denials? |
