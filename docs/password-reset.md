# Admin-issued password reset (US-05)

Written before the code, as the story contract. US-05 is Should in the requirements. It follows
[staff administration](staff-admin.md): Django's `web_app` connection, the account change and its audit row in one
transaction, and a credential that is shown once.

> As a System Admin, I need to reset a forgotten password without ever seeing it, so that resets do not expose
> credentials. Reset issues a one-time temporary password that must be changed at next sign-in; no plaintext
> password is stored or logged. (NFR-02, 164.308(a)(5)(ii)(D))

This story changes no SQL, grants or tables, and adds no migration. The ledger already allows the
`PasswordReset` event for the web connection, and RPT-8 already lists it.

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
   click. Opening it writes nothing and stores a fingerprint of the account's current password hash in the admin's
   session for ten minutes.
3. **Reset** (`POST` to the same URL, CSRF-protected) runs one transaction. It locks the admin and the target, checks
   the fingerprint, makes a readable temporary password, stores only its hash, sets the first-change flag and writes
   the audit row. The response is the hand-off page. The password never appears in a URL, redirect, message,
   session or log, and the page is `no-store`.
4. **Hand-off page** shows the password once: four words and a number, such as `maple-river-quartz-lantern-47`.
   Reloading or going back can't show it again, and a repeated POST doesn't issue another (the confirmation is spent and the fingerprint no longer matches).
5. **At the staff member's next sign-in:** they sign in with the temporary password, pass the authenticator
   check if they have one, are sent to **Change password** and can reach nothing else until they have set a
   new one. This is the existing first-sign-in path, unchanged.

## Service contract (`accounts.staff_admin.reset_staff_password`)

`reset_staff_password(request, *, target_id, expected_fingerprint)` returns a one-shot credential holder (the same
class create uses), or raises:

| Raises | When | Changes |
|---|---|---|
| `StaffAdminDenied` | The actor isn't an active System Admin | Nothing |
| `StaffAccountNotFound` | Bad or unknown ID | Nothing |
| `StaffAdminInvalid` | Target is the admin or is disabled | Nothing |
| `StaffAdminConflict` | The target's hash differs from `expected_fingerprint` | Nothing |
| `StaffAdminUnavailable` | Inside a transaction, database error, or audit failure | Nothing: audit failure rolls back the hash |

On success, in one transaction: `password` is the new hash, `must_change_password` is true, and for an account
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
| POST without a confirmation, or an expired or other account's | Back to the confirmation page with a message | None |
| POST again after a reset (refresh, back button) | Back to the confirmation page; it takes a new confirmation | None |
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

## Verify

- `cd app && python tests/staff_admin_test.py` checks the service on isolated SQLite with an audit stand-in
  (hash, flag, rollback on audit failure, refusals, replay) and the word list.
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

- A temporary password has no clock. For an account without an authenticator it works once. For an account with
  one it keeps working, behind the authenticator and the lockout, until the staff member changes it. A time limit
  needs an issue-time column and a migration; that is a decision for Kayden.
- Temporary passwords here are words and a number (about 42 bits). New accounts still get a 32-character random
  string. Both are single-purpose, replaced at first use and never stored in plain form.
- A reset doesn't unlock the account and doesn't end the person's authenticator enrollment.
- The only recovery for a System Admin who forgot their password is another System Admin, or `manage.py changepassword`
  from the server (no audit row), as the recovery plan says.
