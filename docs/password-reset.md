# Admin-issued password reset (US-05)

Written before the code, as the story contract. US-05 is Should in the requirements. It follows
[staff administration](staff-admin.md): Django's `web_app` connection, the account change and its audit row in one
transaction, and a credential that is shown once.

> As a System Admin, I need to reset a forgotten password without ever seeing it, so that resets do not expose
> credentials. Reset issues a one-time temporary password that must be changed at next sign-in; no plaintext
> password is stored or logged. (NFR-02, 164.308(a)(5)(ii)(D))

Kayden's Wave A design decision adds the time limit: the temporary password is generated and shown once to the
admin, **expires in 24 hours**, and must be changed at first use.

This story changes no SQL procedure, grant or ledger table. It adds one nullable column,
`web.StaffUser.TemporaryPasswordIssuedAt` (migration `accounts/0004`), for the 24-hour limit, and one small table,
`web.StaffResetConfirmation` (migration `accounts/0005`), for the confirmation step. The ledger already
allows the `PasswordReset` event for the web connection, and RPT-8 already lists it.

## Roles

| Role | Page | Why |
|---|---|---|
| System Admin | Allowed, for any other active account | Owns staff accounts (US-01, 02, 04) |
| Everyone else | 403 and one `AccessDenied / StaffAdmin` row | Same guard as the other account pages |
| A System Admin on their own account | Refused | They know their password: **Change password** is the route |
| A disabled account | Refused | It can't sign in; there is nothing to reset |

There is no email address, emailed link or self-service reset. The `password/reset` routes stay closed (D5).

## Flow

1. **Account page** shows **Reset password** for an active account that isn't the admin's own.
2. **Confirmation page** (`GET /accounts/staff/<id>/reset-password/`) says what will happen and asks for a second
   click. It changes no account. It stores one row in `web.StaffResetConfirmation` (migration `accounts/0005`) for
   this administrator and this account: a fresh random nonce, a fingerprint of the account's current password hash
   and the time, good for ten minutes. The same nonce is a hidden field in the form. Opening the page again replaces
   that row's nonce, so only the newest page for that account can be submitted. Other accounts' rows are never
   touched. Nothing is kept in the session: the session backend saves the whole session on every request, so a
   stale save could otherwise bring an old nonce back.
3. **Reset** (`POST` to the same URL, CSRF-protected) runs one transaction. It locks the admin and the target, reads
   the confirmation row for that pair and compares the form's nonce with it. A mismatch (an older tab, another
   account's page, no nonce) or an expired row is refused and changes nothing, so it can't spend a newer
   confirmation. On a match it checks the fingerprint, deletes the row, makes a readable temporary password, stores
   only its hash, sets the first-change flag and the issue time, and writes the audit row. If the audit fails the
   whole transaction rolls back, row included, and the same page can be submitted again. The response is the hand-off page. The password never appears in a URL, redirect, message,
   session or log, and the page is `no-store`.
4. **Hand-off page** shows the password once: four words and a number, such as `maple-river-quartz-lantern-47`,
   and the deadline ("Expires 12/11/2026 9:05 PM UTC", 24 hours after it was issued).
   Reloading or going back can't show it again, and a repeated POST doesn't issue another (the confirmation is spent and the fingerprint no longer matches).
5. **At the staff member's next sign-in:** they sign in with the temporary password, pass the authenticator
   check if they have one, are sent to **Change password** and can reach nothing else until they have set a
   new one. This is the existing first-sign-in path, with the two rules below.
6. **The 24-hour limit.** From the deadline on (24 h 0 min 0 s counts as expired) the temporary password is refused
   at the password step, whether or not the account has an authenticator. `StaffUser.check_password` returns false
   for it, so every sign-in route refuses it with the same message as a wrong password, counts it toward the
   lockout, and ledgers `SignInFailed`. The check runs again when a sign-in completes, so a sign-in that began
   before the deadline can't finish after it. Choosing a new password clears the issue time. A password issued
   at account creation has no issue time and no deadline: it stays valid until its first use, as before.
7. **A sign-in that a reset interrupts.** The password step records a fingerprint of the credential it verified.
   The final step of every sign-in (after the authenticator code, or at once without one) reads the account again
   **under its row lock** and, in that same step, either refuses or writes `SignIn / Success` and creates the
   session. It refuses if the password hash is no longer the one verified, the account is inactive, the temporary
   password has expired (the clock is read after the lock), or no password was verified in this session: the row is
   `SignInFailed / Denied` and the browser goes back to sign-in. So a reset or the deadline can't fall between the
   check and the session, and no `SignIn / Success` is written for a credential that was replaced or expired.
8. **Recovery codes.** allauth spends a recovery code while it validates the form, before our final step. The
   authenticator page therefore makes the same credential check first (without consuming anything) and refuses a
   replaced or expired sign-in before the code is looked at. A refused sign-in leaves the submitted recovery
   code unused.

## Service contract (`accounts.staff_admin.reset_staff_password`)

`open_reset_confirmation(request, *, target_id)` returns the nonce. `reset_staff_password(request, *, target_id, confirmation)` returns a one-shot credential holder (the same
class create uses), or raises:

| Raises | When | Changes |
|---|---|---|
| `StaffAdminDenied` | The actor isn't an active System Admin | Nothing |
| `StaffAccountNotFound` | Bad or unknown ID | Nothing |
| `StaffAdminInvalid` | Target is the admin or is disabled | Nothing |
| `StaffAdminConflict` | No confirmation row for this pair, a different or expired nonce, or the target's hash differs from the fingerprint | Nothing (the row is left as it was) |
| `StaffAdminUnavailable` | Inside a transaction, database error, or audit failure | Nothing: audit failure rolls back the hash |

On success, in one transaction: `password` is the new hash, `must_change_password` is true,
`temporary_password_issued_at` is the current time in whole seconds (the handoff's `expires_at` is 24 hours later),
and for an account
**with no authenticator** `last_login` is cleared. That makes the one-use rule for the temporary password apply
again (it works for one sign-in). Then `audit.usp_LogSecurityEvent` writes
`PasswordReset / Success / StaffUser / <target id>` with the admin's ID and the client address.

What a reset does **not** do: it doesn't touch the authenticator or recovery codes, doesn't clear a lockout (use
**Unlock account**; the page says so), doesn't change the role and never shows the old password.
Changing the hash ends every open session the staff member has, because Django ties a session to the password hash.

## Expected denials

| Request | Result | Audit |
|---|---|---|
| Anonymous | Redirect to sign-in | None |
| Not a System Admin (GET or POST) | 403 | `AccessDenied / Denied / StaffAdmin`, one row, no target |
| POST without a CSRF token | 403 | None |
| POST with no nonce, an older page's nonce, another account's nonce, or after ten minutes | Back to the account page: "out of date or already used"; any newer confirmation survives | None |
| Sign in with a reset password at or after 24 hours | The wrong-password message; counts toward the lockout | `SignInFailed` |
| Finish a sign-in (authenticator code) after the password was reset or expired | Back to sign-in | `SignInFailed / Denied` |
| POST again after a reset (refresh, back button) | Back to the account page: the confirmation was spent | None |
| Two POSTs at once, or a stale tab | "Changed after you confirmed" on the account page | None; only the first writes |
| Own account, or a disabled account | Account page with a message | None |
| Unknown account | 404 | None |
| Audit or database failure | 503 with no detail; the old password still works | None |

## Audit behavior

One `PasswordReset` row per reset, written in the same transaction as the hash, so neither can exist without the
other. `Detail` is empty and no row holds a password. The staff member's later change adds the existing
`AccountChanged / StaffPassword`. RPT-8 (**Security events**, event type **Password reset**) lists the reset for
the Practice Manager and the System Admin.

## Manual acceptance (Kayden)

Synthetic accounts only. Use the System Admin (`itcontract`) and a spare Nurse or Front Desk account.

1. Open **Accounts**, then the spare account. Expect a **Reset password** button. Open your own account: no button.
2. Press it. Expect a confirmation page naming the person, saying their current password stops working, that open
   sessions end and that it doesn't unlock the account. Press **Cancel**: nothing changes.
3. Press **Reset password** again, then **Reset password** on the confirmation. Expect one hand-off page with a
   password like `maple-river-quartz-lantern-47`. Press Back, then reload: the password isn't shown again.
4. In a separate private window, sign in as the spare account with its **old** password: refused. With the temporary
   password: an account with an authenticator asks for the code first; then **Change password** is the only page.
   Try opening patient search: you are sent back to **Change password**. Set a new password and reach the home page.
5. Try the temporary password again in a third window: refused.
6. With the spare account signed in in another browser before step 3, click anything there: it is signed out.
7. As the Practice Manager, run **Security events** for **Password reset**: one row naming the admin, the account and
   the time, with no password.
8. As Billing, open `/accounts/staff/<id>/reset-password/`: 403 and one denied row.
9. Open the confirmation page in two tabs, then press **Reset password** in the first (older) tab: expect "out of date" and no
   new password. The second tab still works. The same holds when the older page is for another account.
10. The hand-off page shows an expiry 24 hours ahead. (The 24-hour refusal is checked by the automated tests with a
    controllable clock; to see it by hand, wait, or ask for the issue time to be moved back in the disposable database.)
11. Start a sign-in as an account with an authenticator, stop at the code page, reset that account in the admin's
    browser, then enter the code: expect to be sent back to sign-in.

## Verify

- `cd app && python tests/staff_admin_test.py` checks the service on isolated SQLite with an audit stand-in
  (hash, flag, issue time, rollback on audit failure, refusals, replay) and the word list.
- `cd app && python tests/password_reset_signin_test.py` signs in through the real URLs with a controllable clock:
  one second before and at the deadline, with and without an authenticator, a sign-in finishing after the deadline,
  a deadline or a replacement that lands as the row lock is taken, a reset between the password step and the
  authenticator code, and that a refused sign-in leaves the recovery code unused.
- `cd app && python manage.py test accounts.test_password_reset` checks the pages, CSRF, the confirmation,
  denials and that no page with a form uses `no-referrer`.
- `python app/tests/check_password_reset.py` on a disposable `db_lab2_<suffix>` database signs in with real MFA,
  resets a real account, and compares the ledger with this document.

## Notes for Prof. Enke

- **What it is:** one new action beside create, disable and unlock, using the same guards.
- **Why a fingerprint?** A double click or a refresh would otherwise make a second password and silently replace the
  one just shown. The fingerprint turns each confirmation into a single use without a table.
- **Enke might ask:** "Can the admin see the password later?" No. Only a hash is stored, the page is `no-store`,
  and nothing in the session or ledger holds it.
- **Enke might ask:** "Can an admin lock someone out by resetting repeatedly?" They can force a change, which is
  the purpose; every reset is a ledger row for the Practice Manager.

## Known limits

- The 24 hours are measured from the recorded issue time on the server's clock. Reset again for a new one.
- A person already signed in when the deadline passes can still change the temporary password; the change form
  checks the hash directly. If their session is idle-locked after the deadline, unlocking with the temporary
  password is refused and they must be reset again.
- Temporary passwords here are words and a number (about 42 bits). New accounts still get a 32-character random
  string. Both are single-purpose, replaced at first use and never stored in plain form.
- A reset doesn't unlock the account and doesn't end the person's authenticator enrollment.
- Two administrators resetting each other's accounts at the same instant could deadlock; one sees an error and nothing changes.
- The only recovery for a System Admin who forgot their password is another System Admin, or `manage.py changepassword`
  from the server (no audit row), as the recovery plan says.
