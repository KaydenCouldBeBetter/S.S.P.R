# Front Desk corrections

Front Desk can correct an active patient's date of birth or sex at birth and
cancel an encounter while it is CheckedIn. Identity correction takes the
patient ID, the eight-byte version from Patient_Get, either or both new
values, and a fixed reason. Cancellation takes the selected patient ID,
encounter ID and a fixed reason. Both take an actor ID and optional client IP
and return no result sets. The patient schema's F, M, X and U constraint
defines the supported sex codes.

The procedures use the shared actor guard. Other runtime roles have no grant.
A stale version returns 50004, an inactive patient or ineligible encounter
returns 50005, a missing or out-of-scope record returns 50003, and invalid
input returns 50006. Each success adds one Update ledger event with the object
and patient IDs and NULL Detail. The fixed reason and actor are stored on
the temporal record. SQL checks cancellation eligibility under an update lock.

Search and registration open the workspace with an opaque, session-bound
handle. A new selection replaces the previous Front Desk selection. The
cancellation control lists only checked-in encounters for the selected patient.
SQL can still refuse one once vitals, a note or a diagnosis exist; Front Desk then sees a plain
"can no longer be cancelled" page.

**Enke might ask:** What happens if charting and cancellation race? Cancellation and
every charting write lock the encounter row first, so the second operation sees the
first committed state: either the cancel wins and charting is refused, or care is
recorded and the cancel is refused.

## Acceptance

- Verify the grant matrix, both procedures' guards, stale and repeated saves,
  invalid parameters, temporal versions and minimal ledger entries.
- Exercise the normal HTTP workflow using real MFA and CSRF, including an
  out-of-session handle, a different patient encounter and a wrong-role denial.
- Kayden can sign in as synthetic Front Desk (rfontaine), open a synthetic
  patient, correct one identity field, then check in and cancel that visit.
  Expect the corrected value and a cancelled encounter. Have an MA save vitals,
  or a Provider draft a note, on a new visit before attempting cancellation and
  confirm Front Desk cannot cancel it. The web app keeps the visit in
  CheckedIn while care is recorded, so recorded vitals, a note or a diagnosis
  are what block cancellation. As Billing (sivers), open the same workspace URL and expect a refusal.
