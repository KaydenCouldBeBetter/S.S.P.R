# Emergency (break-glass) access page (US-20)

Written before the code, as the story contract. US-20 is Should in the requirements; the written emergency
procedure ([recovery plan](security-recovery-plan.md), section 5) stays Must and is updated by the coordinator.

> As a Nurse or Medical Assistant, I need emergency (break-glass) access to the full chart with a stated reason,
> so that care is never blocked. Reason required; access is time-limited to the session; every use is flagged in
> the audit log and on the Practice Manager's report. (E11, NFR-06, NFR-14, 164.312(a)(2)(ii))

This story adds a page over the existing procedures. It changes no procedure, grant or ledger table. It adds one
small Django table, `web.BreakGlassHold` (migration `patients/0001_initial`), explained under the Django contract.

## Roles

| Role | Page | Why |
|---|---|---|
| Nurse, Medical Assistant | Allowed | The only roles `api.usp_BreakGlass_*` accept and `50_grants.sql` grants |
| Provider | Refused | Already has the full chart |
| Front Desk, Billing, Practice Manager, System Admin | Refused | No grant; the requirement names only Nurse and MA |

The view checks the role first, then the database checks it again: `app.usp_RequireActor` needs the staff
member's role to match the database user on the connection (`rt_nurse` or `rt_ma`).

## Pages

| URL | Method | What it does |
|---|---|---|
| `/patients/break-glass/` | GET, POST | Explains the rules and searches for the patient. A search is a CSRF-protected POST |
| `/patients/break-glass/select/` | POST | Chooses one patient from the latest search results and redirects to the reason page |
| `/patients/break-glass/<handle>/` | GET, POST | Shows the chosen patient's name and birth date; POST sends the reason and starts access |
| `/patients/break-glass/<handle>/chart/` | GET | Reads and shows the full chart |
| `/patients/break-glass/<handle>/end/` | POST | Ends the page's hold on the access |

`<handle>` is `secrets.token_urlsafe(18)`, issued per step and kept in the encrypted session, as the chart's
handle is. The URL never holds a patient ID, name, reason or search term. A handle works only in the session
that issued it and only for its own step: the reason page's handle cannot open the chart.
Search results offer a patient only if the same session's latest search returned it (up to 50 entries,
five minutes), so a patient ID cannot be guessed into the form.

## Database contract (existing, not changed)

`api.usp_BreakGlass_Start @ActingUserId, @PatientId, @Reason nvarchar(400), @ClientIp, @BreakGlassId OUTPUT`

- Roles: `Nurse,MedicalAssistant`. Reason, once trimmed, needs 10 or more characters (error 50006). Unknown
  patient is 50003. Wrong role or user is 50001 with an `AccessDenied` row; a caller inside a transaction is 50002.
- In one transaction it inserts `audit.BreakGlassAccess` (the reason, start and expiry four hours later) and
  an `AuditEvent` row: `BreakGlass / Success / BreakGlassAccess / PatientId / ObjectId = BreakGlassId`.
- The reason lives only in the append-only ledger table. It is never copied into `AuditEvent.Detail`.

`api.usp_BreakGlass_GetChart @ActingUserId, @PatientId, @BreakGlassId, @ClientIp`

- Needs this user's own unexpired entry for this patient; anything else is 50001 and an `AccessDenied` row
  (`BreakGlass_GetChart`) naming the patient.
- Writes `View / Success / BreakGlassChart / PatientId / ObjectId = BreakGlassId`, commits, then returns nine
  result sets in this order. Django checks every column list and count, and fails closed on any difference.

| # | Set | Columns |
|---|---|---|
| 1 | patient (1 row) | PatientId, MRN, FirstName, MiddleName, LastName, DateOfBirth, SexAtBirth, Phone |
| 2 | problems | ProblemId, DiagnosisCode, Description, Comment, OnsetDate |
| 3 | medications | MedicationId, DrugName, DoseAmount, DoseUnit, Route, Frequency, StartDate, LastChangedAtUtc, LastChangedBy |
| 4 | allergies | AllergyId, Allergen, AllergenType, Reaction, Severity, OnsetDate |
| 5 | vitals | VitalsId, EncounterId, TakenAt, SystolicMmHg, DiastolicMmHg, PulseBpm, TempF, WeightLb, HeightIn, SpO2Pct |
| 6 | encounters | EncounterId, CheckInAt, Status, SignedAt, NoteText, Assessment, PlanText |
| 7 | addenda | AddendumId, EncounterId, AddendumText, CreatedAtUtc |
| 8 | diagnoses | EncounterId, DiagnosisCode, Sequence, Description |
| 9 | amendments | AmendmentId, EncounterId, RequestedOn, RequestedBy, TargetDescription, AmendmentText, Decision, DenialReason, RecordedAtUtc |

There is no insurance in the break-glass chart. Searching uses the existing `api.usp_Patient_Search` (a `Search` row).

## Django contract

1. The view refuses an anonymous request by redirecting to sign-in. An active staff member in another role
   gets a 403 (shown as the shell's Access denied page, spec 08 §9.7) and one `AccessDenied / Denied / BreakGlass` row (`audit.usp_LogSecurityEvent`) with no
   patient. That check runs before CSRF and method checks, as the report pages do.
2. **Reason** is required, 10 to 400 characters after trimming (SQL counts UTF-16 units). It travels only in the
   POST body and is excluded from exception reports (`sensitive_post_parameters`). Error messages never repeat it.
3. On success the session keeps `{handle, patient_id, break_glass_id, label, started}` in one slot, and `BreakGlassHold`
   gets one row for the entry and the user (entry ID, user ID, start and end times: no patient, no reason).
   Opening a hold ends **every other open hold of that user in the database**, in the same transaction and after
   locking the user's account row, so two starts at once (two tabs, two sessions) leave exactly one open hold, and a
   failure leaves the old hold as it was and the new entry unpublished. Signing out, including a forced sign-out,
   ends the user's open holds (a signal hook; best effort). A session that simply expires has no hook: its hold
   can't be reached, and ends at the next start or the entry's four hours. Signing out, the 12-hour limit
   and a disabled account all drop the session and with it the slot. This is "time-limited to the session". The
   database also stops reading four hours after the start, and the page then says access has ended.
4. **End emergency access** sets `ended_at` on the hold in one UPDATE, removes the slot and redirects to the
   **Emergency access ended** page (no patient identifiers). If the UPDATE fails the emergency bar stays, with
   "Couldn't end emergency access. Try again; it will still end at …", and access stays as it was. The ledger is append-only, so nothing is written to it, and the
   entry stays on record until it expires.
   *Why a table:* the session backend saves the whole session on every request. A slow request that loaded the
   session before the end could save its older copy back and bring the slot back. Every chart load therefore
   checks the hold (open, this user's) before it calls SQL, so an ended access stays ended whatever the session says.
5. The hold is checked before the read and again just before the page is returned; if access was ended in between,
   the page is withheld (403). Every chart page load calls `usp_BreakGlass_GetChart` again, so every view is its own `View` row. Nothing is
   cached: responses are `no-store`.
6. Every chart page starts with the emergency bar (spec 08 §9.2): "Emergency access active · ends <time>
   (N h N min left)", when it started, that everything opened is audited, and **End emergency access**. The
   end time is the `started` time Django recorded when `usp_BreakGlass_Start` returned plus four hours, so it can
   trail the database's `ExpiresAtUtc` by the round trip; SQL still enforces the real expiry. The chart is read
   only: summary cards (allergies, medications, problems, latest vitals, last signed note), then the full record.
   The **Emergency access** navigation item shows an **Active** badge while the slot is open.
7. Layout is `staff/base.html`, with the account links and **Sign out**. Its referrer policy is `same-origin`
   (a `no-referrer` page makes browsers send `Origin: null` and Django refuses the form). A test fails if any
   page with a form uses `no-referrer`.

## Expected denials

| Request | Result | Audit |
|---|---|---|
| Anonymous | Redirect to sign-in | None |
| Provider, Front Desk, Billing, Practice Manager, System Admin | 403 Access denied page | `AccessDenied / BreakGlass`, no patient, one row per request |
| POST without a CSRF token | 403 | None |
| Reason missing or under 10 characters | Page again with an error, status 400 | None (SQL isn't called) |
| Reason over 400 characters | Same | None |
| Patient not from the latest search | 400 "Choose a patient from the latest search results." | None |
| Handle from another session, an old handle, or the wrong step's handle | 404 (chart and end: the ended page, no patient) | None |
| Chart after the access was ended, even by a stale session copy | 403 Emergency access ended page | None (refused before SQL) |
| Chart after the four hours | 403 Emergency access ended page, "(4 hours)" | `AccessDenied / BreakGlass_GetChart` with the patient |
| Database unavailable | 503 with no detail | None |

## Audit behavior

| Step | `AuditEvent` rows |
|---|---|
| Search on the page | `Search / Success` (existing procedure) |
| Start | `BreakGlass / Success / BreakGlassAccess`, patient, entry ID; ledger row with the reason |
| Each chart load | `View / Success / BreakGlassChart`, patient, entry ID |
| Refusal | `AccessDenied` as above |

The break-glass, view and denial rows leave `Detail` empty; the search row holds only its result count. The reason is shown to the Practice Manager in RPT-6 (access by patient) and RPT-8
(security events), and break-glass uses are counted in RPT-7. The System Admin sees RPT-8 without it.

## Manual acceptance (Kayden)

Use synthetic users and synthetic patients only.

1. Sign in as the synthetic Nurse or Medical Assistant (MFA). Open **Emergency access** in the navigation.
   Expect the explanation and a search box. Search by last name or date of birth. Choose a patient.
2. Expect the patient's name and birth date, a warning that the use is recorded and reported, and a reason box.
   Submit with "urgent" (6 characters). Expect an error and no access. Submit a real reason (10 or more
   characters). Expect the full chart: problems, medications, allergies, vitals, visits with notes, addenda,
   diagnoses and amendments, and the red emergency bar with the end time.
3. Check the address bar and browser history: no name, ID or reason. Reload the chart page: it still works.
4. Press **End emergency access**. Expect **Emergency access ended** with no patient details. Press Back:
   expect the ended page again, still with no patient details. Sign out and in again: the earlier chart
   address must not open.
5. Sign in as the Provider, then Billing, and open `/patients/break-glass/`. Expect 403 each time.
6. Sign in as the Practice Manager and run **Who opened a patient's record** (RPT-6) for that patient and **Security
   events** (RPT-8). Expect your break-glass row with the reason, the chart views, and the two refusals from step 5
   under Access denied.

## Verify

- `cd app && python manage.py test clinical.test_break_glass` runs the contract, view and template checks.
- `python app/tests/check_break_glass.py` on a disposable `db_lab2_<suffix>` database signs in with real MFA as
  the Nurse and MA, runs the flow with CSRF enforced, and compares the ledger rows with this document.

## Notes for Prof. Enke

- **What it is:** a page over `usp_BreakGlass_Start` and `usp_BreakGlass_GetChart`, with no new SQL.
- **Why this approach:** the database holds the rule (role, reason length, expiry, one patient, one user), so
  the page cannot widen access. The page keeps the entry ID in the session, as the procedure's comment says.
- **Enke might ask:** "What stops a nurse from using it on every chart?" Nothing technical: the AMA note (E11)
  says universal break-glass adds burden HIPAA doesn't require. Each use writes a reason and a view row, and
  the Practice Manager reviews them in RPT-6 to RPT-8. The recovery plan's one-business-day review is the control.

## Known limits

- **An in-flight read can finish after End succeeds.** The hold check and the SQL read use separate connections.
  A request that passed the first check may read the chart while End runs. The second check withholds the page if
  End has landed by then, but a request that passes the second check a moment before End still returns its page,
  and the page is not recalled once sent. The read is audited (`View / BreakGlassChart`), SQL still enforces the
  ledger entry's own four-hour expiry on every read, and the window is the length of one request. Closing it
  fully would need the hold check and the read in one database transaction, which the runtime connections can't
  share (the hold is on the web connection, the chart on the role's).

- Ending access doesn't shorten the database entry. It ends the page's hold on it; the entry stays valid in SQL
  until its four hours pass, but nothing in the app can reach it.
- Starting writes the ledger entry first and the hold second. If the hold can't be written, the page shows an
  error and the entry is unused; the next attempt makes a new entry.
- One active emergency access per session. A second one replaces the first in that session.
- The navigation link is on the shared staff pages; the chart and report layouts don't show it.
- The 15-minute idle lock applies, and unlocking keeps the emergency access.
- At the four-hour deadline, or when **End emergency access** is chosen in another tab, `shell.js` hides the
  open chart at once and reloads it; the server then shows the "ended" page. The other tabs hear about an end
  through `localStorage` when the "ended" page loads after the server has ended the access (a time only,
  no patient data; one emergency access per session, so no handle is needed). The tab where End was
  chosen hides the chart as soon as the form is submitted. The server's checks are still the rule; this
  only stops an old page staying on screen.
- The emergency chart's allergy card uses the banner's order and tones. With no active allergies it says the
  emergency view can't show whether that was confirmed, and to ask the patient.
