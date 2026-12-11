# Acceptance walkthrough

Every workflow, by hand, on `db_lab2`. Written Dec 11, 2026 from the code at `3d70914`. All data is synthetic.
Kayden does the browser steps; Claude runs the terminal steps, checks the ledger and records results.
Allow about two hours. This replaces sections 1 to 3 of [demo-drill.md](demo-drill.md) for acceptance.

Mark each step **P** (pass), **F** (fail) or **S** (skipped). For a failure, note the step ID, what you did and
what you saw. Don't paste patient details or passwords into notes.

## 0. Setup

**Server.** From the repository root (skip if it is already running on port 8000):

```bash
./scripts/start_sql.sh
set -a; . ./.env; set +a
.venv/bin/python app/manage.py runserver 127.0.0.1:8000 --insecure
```

The `axes.W006` warning is expected. Open <http://127.0.0.1:8000>.

**One account per browser session.** Sign out before switching, or use separate browser profiles. Two private
windows of the same browser share a sign-in. `localhost` and `127.0.0.1` keep separate sign-ins.

**Accounts** (state checked Dec 11):

| Account | Role | Password | Authenticator |
|---|---|---|---|
| `rfontaine` | Front Desk | Set | Set up |
| `tsalas` | Medical Assistant | Set | At first sign-in |
| `jbeck` | Nurse | Set | At first sign-in |
| `mwhitcomb` | Provider | Set | At first sign-in |
| `sivers` | Billing | Set | At first sign-in |
| `lmercer` | Practice Manager | Set | At first sign-in |
| `itcontract` | System Admin | Set | At first sign-in |

Forgot one: `.venv/bin/python app/manage.py changepassword <name>` (writes no audit row).

**Patients used here**

| Name in this guide | Who | Use |
|---|---|---|
| **P1** | Victoria Tucker, born 07/17/1960 (seeded, has a medication and allergies) | The main visit |
| **P2** | Walter Testcase, born 03/14/1991, phone 5855550199 (you register) | Take-over |
| **P3** | Wanda Testcase, born 03/14/1991, phone 5855550198 (you register) | Duplicate warning, cancel |

## 1. Sign-in (every account, as you reach it)

| ID | Do | Expect | P/F |
|---|---|---|---|
| A1 | First sign-in with password | Authenticator setup page; no other page opens until done | |
| A2 | Scan, enter the code, save the recovery codes | Lands on the role's start page: search (Front Desk, MA, Nurse, Provider), Reports (Billing, Manager), Accounts (Admin) | |
| A3 | Sign out, sign in again | Password, then code | |
| A4 | Open `/accounts/password/reset/` and `/accounts/email/` | Not found | |
| A5 | Click your name in the top bar | **Your account** shows the password form and two-factor together; no way to turn two-factor off | |
| A6 | **View codes** (may ask for your password), then **Next** | Codes listed; **Next** returns you to your home page | |

## 2. Front Desk (`rfontaine`)

| ID | Do | Expect | P/F |
|---|---|---|---|
| B1 | Search with one letter | Refused: needs two letters, a birth date or a 10-digit phone | |
| B2 | Search `Tuck` | P1 listed; address bar shows no name | |
| B3 | **Register a patient**: P2 | "Patient registered", then P2's check-in page | |
| B4 | Register P3 | **Possible duplicate records** lists P2 | |
| B5 | Choose a reason, **Register separate patient** | P3 registered | |
| B6 | On P1, **Open check-in**, change phone to 5855550101, **Save contact** | "Contact information saved." | |
| B6a | Open check-in for a patient with no insurance | Amber warning with a warning sign; **Add insurance** already open | |
| B7 | Add insurance (rank 2) to P1; then try a second active rank 2 | First saves; second refused | |
| B8 | Check P1 in with Whitcomb | "Patient checked in." | |
| B9 | Check P1 in again | "This patient is already checked in today." | |
| B10 | Check P2 in with **Okafor** | Checked in | |
| B11 | Check P3 in, then **Cancel check-in** with a reason | "Check-in cancelled." | |
| B12 | On P3, **Correct date of birth or sex** | "Patient identity corrected." | |
| B13 | Open P1 in two tabs; save contact in one, then in the other | Second says the record changed | |
| B14 | Look over every page | No problems, medications, notes or vitals anywhere | |

### 2a. Set the restore point

| ID | Who | Do |
|---|---|---|
| R1 | Claude | `./scripts/restore_drill.sh now` (write down the time) |
| R2 | Front Desk | Change P1's phone to 5855550102 (the "mistake") |
| R3 | Claude | `./scripts/restore_drill.sh log` |

## 3. Medical Assistant (`tsalas`)

| ID | Do | Expect | P/F |
|---|---|---|---|
| C1 | **Today** | P1 and P2 listed as Checked in; P3 absent | |
| C2 | Open P1 from the list | Chart summary; allergies in the banner; no **Visits** tab, no diagnosis codes | |
| C3 | **Vitals**: save chief complaint and notes | "Intake saved."; still there after reload | |
| C4 | Open intake in two tabs; save one, then the other | Conflict shows saved text beside your draft | |
| C5 | Vitals: 80 / 90 | Refused: systolic must exceed diastolic | |
| C6 | Vitals: 135 / 85, "Neither pregnant nor…" | Saves, with a Stage 1 notice | |
| C7 | Vitals: 185 / 125, same context | **Check before saving** with a severe warning; **Go back and edit** keeps the entries | |
| C8 | Again, then **Save vitals** on the check page | Saved once | |
| C9 | Vitals: 150 / 110, "Currently pregnant" | Pregnancy warning before saving (leave it unsaved with **Go back and edit**) | |
| C10 | **Mark in error** on the 135 / 85 reading | Stays in history as "Entered in error" | |
| C11 | **Medications** | No add or change buttons | |
| C12 | **Flag a difference** on a medication | "Flag sent for review." | |

## 4. Nurse (`jbeck`)

| ID | Do | Expect | P/F |
|---|---|---|---|
| D1 | Open P1 from **Today**; **Resolve flag** | "Flag resolved." | |
| D2 | **Add medication** | Listed | |
| D3 | **Change dose or status** without a reason, then with one | Refused, then saved | |
| D4 | **History** on it | Both doses, who and why | |
| D5 | Add an allergy (reaction and severity), then the same allergen again | Second says it is already on the active list | |
| D6 | Mark that allergy **EnteredInError** | Confirmation page; kept under inactive entries | |
| D7 | **Mark list reviewed with patient today** on both lists | Review stamp with your name | |
| D8 | **Problems** and **Visits** | Readable; no edit, sign or add controls | |
| D9 | **Reports**: Follow-up due, Blood pressure above goal | Rows run; a name opens the chart; **Print report** works | |

## 5. Provider (`mwhitcomb`)

| ID | Do | Expect | P/F |
|---|---|---|---|
| E1 | **Today**, then **My visits** | **All providers** shows P1 and P2; **My visits** shows P1 only | |
| E2 | P1 **Summary** | Problems, medications, allergies, latest vitals, last signed visit | |
| E3 | **Problems**: search `I10`, add with onset date, then **Resolve** | Moves to history with both dates | |
| E4 | **Visits** → **Open visit** (today) | Intake from C3 shown | |
| E5 | Write note, assessment, plan; **Save draft** | "Draft saved" | |
| E6 | Find and add a diagnosis code | Listed with position 1 | |
| E7 | **Review and sign** → **Sign visit** | Signed and locked; no edit boxes | |
| E8 | **Add addendum**; then refresh and resubmit | Added once; the resubmit is refused | |
| E9 | **Correct diagnosis codes**: change a position without a reason, then with one | Refused, then saved | |
| E10 | **Record amendment**, Accept | Appears beside the note; original text unchanged | |
| E11 | Record another, Deny with no ground, then with one | Refused, then saved with the ground | |
| E12 | Open P2's visit (assigned to Okafor) | Read-only, **Take over this visit** | |
| E13 | Take over with a 5-character reason, then a real one | Refused, then assigned to you | |
| E14 | Write a note on P2 but don't add a code; sign | Signed | |
| E15 | Reports: **Signed visits missing codes** | P2's visit listed | |
| E16 | Reports: **Export a patient's record** for P1 | Printable record with the amendments; print preview looks right | |

## 6. Emergency access (`tsalas` or `jbeck`)

| ID | Do | Expect | P/F |
|---|---|---|---|
| F1 | **Emergency access** (from Patient search) → search `Tuck` → **Continue to reason** | Name, birth date and a recorded-use warning | |
| F2 | Reason `urgent` | Refused, no access | |
| F3 | A reason of 10+ characters → **Start emergency access** | Full chart with notes, addenda and amendments, marked as emergency access | |
| F4 | Check the address bar; reload | No name, ID or reason; still works | |
| F5 | Look at the denied amendment | Ground reads as words (see Watch for, W2) | |
| F6 | **End emergency access**, then Back | Chart does not open again | |
| F7 | As Provider, then Billing, open `/patients/break-glass/` | Refused | |

## 7. Billing (`sivers`)

| ID | Do | Expect | P/F |
|---|---|---|---|
| G1 | **Encounters for billing** for today | P1 and P2, payer and codes; no notes or vitals | |
| G2 | **Download CSV**, open it, then delete the file | Same rows; recorded as an export | |
| G3 | Date range over three months | Refused | |
| G4 | **Signed visits missing codes** | P2 listed; names are not chart links | |
| G5 | **Patient search** | Results with no way to open a record | |

## 8. Practice Manager (`lmercer`)

| ID | Do | Expect | P/F |
|---|---|---|---|
| H1 | **Visit volume** | Monthly table and chart, no patient names | |
| H2 | **Who opened a patient's record**: Tucker + 07/17/1960 | Front Desk, MA, Nurse, Provider actions; emergency access with its reason | |
| H3 | **What a staff member accessed**: `tsalas` | Emergency access first; counts shown | |
| H4 | **Security events** | Refusals from F7, enrollments, emergency use with reason | |
| H5 | **Export a patient's record** with a request-received date | Respond-by date is 30 days later | |
| H6 | **Practice settings**: change follow-up months | "Practice settings saved."; shown under Recent changes | |
| H7 | Two tabs: save in one, then the other | Second reports a conflict | |
| H8 | **Put the original value back** (6) | | |

## 9. System Admin (`itcontract`)

Use a second browser profile (or `localhost:8000`) for the new person, "Nate Newhire" (`nnewhire`, Front Desk).

| ID | Do | Expect | P/F |
|---|---|---|---|
| I1 | **Create account** | Temporary password shown once; gone if you go back | |
| I2 | As `nnewhire`: sign in, change password, set up authenticator | In that order; lands on search | |
| I3 | Sign out; five wrong passwords | Locked | |
| I4 | Admin: filter **Locked**, **Unlock account** | "Password lockout cleared."; correct password works | |
| I5 | Leave `nnewhire` signed in. Admin: **Reset password**, confirm | Four words and a number, with an expiry time | |
| I6 | `nnewhire` clicks anything | Signed out | |
| I7 | Sign in with the old password | Refused | |
| I8 | Sign in with the temporary one + code | Must choose a new password | |
| I9 | Open Reset password in two tabs; confirm the newer, then the older | Older says it is out of date | |
| I10 | Open your own account | No **Reset password** | |
| I11 | Sign `nnewhire` in, then **Disable account** | Their next click returns to sign-in; they can't sign in | |
| I12 | **Security events** | Created, locked, reset, disabled; patient details hidden | |
| I13 | Open `/patients/search/` | Refused | |

## 10. Session lock

Start a second server with short timers, then use `localhost:8002`:

```bash
DJANGO_SESSION_IDLE_SECONDS=60 DJANGO_SESSION_MAX_SECONDS=300 \
  .venv/bin/python app/manage.py runserver localhost:8002 --insecure
```

| ID | Do | Expect | P/F |
|---|---|---|---|
| J1 | Open a chart, wait 70 seconds, reload | **Screen locked**; no patient data | |
| J2 | Wrong password | Stays locked | |
| J3 | Right password, **Unlock** | Back on the same page, no code asked | |
| J3a | **Lock** in the top bar | **Screen locked** at once | |
| J4 | As `tsalas`, search, wait 70 seconds, then click **Open chart** | Lock; after unlocking, "Method Not Allowed" (known, see Watch for, W1). Go back to **Patient search** and open the chart again | |
| J5 | After 5 minutes, click anything | Full sign-in with code | |

Stop this server afterwards. One real 15-minute wait on port 8000 is worth doing during a break (J6): after 14 minutes,
choose **Stay signed in** on **Are you still there?**.

## 11. Wrong role, by address

Paste each address while signed in as the role. Every "No" must show a refusal.

| Address | Front Desk | MA | Nurse | Provider | Billing | Manager | Admin |
|---|---|---|---|---|---|---|---|
| `/patients/search/` (run a search) | Yes | Yes | Yes | Yes | Yes | No | No |
| `/patients/register/` | Yes | No | No | No | No | No | No |
| `/patients/today/` | No | Yes | Yes | Yes | No | No | No |
| `/patients/break-glass/` | No | Yes | Yes | No | No | No | No |
| `/reports/` | No | No | Yes | Yes | Yes | Yes | Yes |
| `/reports/billing-encounters/` | No | No | No | No | Yes | No | No |
| `/settings/` | No | No | No | No | No | Yes | No |
| `/accounts/staff/` | No | No | No | No | No | No | Yes |

Also (K9): copy a chart address, sign out, sign in as someone else and paste it. It must not open.

## 12. Backups, encryption, audit (Claude runs, Kayden watches)

| ID | Check | Expect | P/F |
|---|---|---|---|
| L1 | `./scripts/restore_drill.sh restore "<time from R1>"` | Restored and checked; note the seconds | |
| L2 | `DB_NAME=db_lab2_restore .venv/bin/python app/manage.py runserver localhost:8001 --insecure`, sign in as `rfontaine`, open P1 | Phone 5855550101; port 8000 still shows 5855550102 | |
| L3 | `systemctl --user list-timers db-lab-2-backup.timer` and the service journal | Runs every 30 minutes, no failures | |
| L4 | `is_encrypted` in `sys.databases` | 1 for `db_lab2` | |
| L5 | `.venv/bin/python app/tests/check_transport_encryption.py` | All pass | |
| L6 | Ledger rows for the steps above (`audit.AuditEvent`) | One row per action under the right staff; no names or search terms in `Detail` | |
| L7 | `sys.tables.ledger_type_desc` for `audit` | Append-only | |

The restored copy `db_lab2_restore` stays until you ask to drop it.

## Watch for

Found by reading the code. **None of these is reproduced yet.**

| ID | Suspicion | Where |
|---|---|---|
| W1 | If the screen locks on a button press that only accepts POST (open a chart or vitals, end emergency access, resolve a flag), unlocking sends a plain GET there and shows "Method Not Allowed" | `accounts/middleware.py`, `SessionLockView` |
| W2 | The emergency chart prints the denial code (`AccurateAndComplete`) instead of its wording | `patients/break_glass/chart.html` |
| W3 | The lock screen always says 15 minutes, even with a different timer | `accounts/session_locked.html` |

Known limits, not failures:

- Nothing in the app marks a visit Roomed or With provider, so **Today** shows "Checked in" until signing.
- A temporary password from account creation doesn't expire; one from a reset lasts 24 hours.
- The 24-hour and 12-hour limits are covered by automated tests, not by this walkthrough.

## Results

| Area | Date | Pass | Fail | Skipped | Notes |
|---|---|---|---|---|---|
| 1 Sign-in | | | | | |
| 2 Front Desk | | | | | |
| 3 Medical Assistant | | | | | |
| 4 Nurse | | | | | |
| 5 Provider | | | | | |
| 6 Emergency access | | | | | |
| 7 Billing | | | | | |
| 8 Practice Manager | | | | | |
| 9 System Admin | | | | | |
| 10 Session lock | | | | | |
| 11 Wrong role | | | | | |
| 12 Backups and audit | | | | | |
