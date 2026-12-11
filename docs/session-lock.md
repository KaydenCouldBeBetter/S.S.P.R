# Staff session lock (US-03/06)

After 15 minutes without activity, a staff session with verified MFA shows
the **Screen locked** page (spec 08 §9.1, screen 10b). The password is checked using
the existing allauth and Axes rules. On success, the app rotates the session
key and returns to the original path as a GET. A submitted POST is discarded.

At 12 hours, the verified session needs a new sign-in and MFA. Legacy
sessions without timestamps also need a new sign-in because their deadline
cannot be established. A password-only enrollment session expires on idle.
Staff who already set their permanent password can sign in with it and
resume enrollment. The browser-close setting still applies.

Staff must finish the initial password change in the browser session
that consumed their one-use temporary password. If it expires, including
a pending session without timestamps when this feature rolls out, the
temporary password cannot start a new session. Contact the System Admin.
The System Admin can issue a new temporary password with **Reset password**
([password-reset.md](password-reset.md)).

Successful reauthentication records `SignIn / Success` with the object
type `SessionUnlock`, using the existing audit procedure and ledger.
Failed passwords follow the existing password failure audit and account
lockout path. Successful session unlock preserves the failure window.
A full sign-in still uses Axes' existing reset-on-login behavior. An audit
failure leaves the session locked. Lock and error responses use `no-store`.

## Lock button, idle warning and keepalive (spec 08 §9.1)

- **Lock** in the app bar POSTs `action=lock` to the lock URL. The session is marked locked
  (`staff_locked_at`), a `SignOut / SessionLock` row is written through the same audit procedure, and the lock
  page opens. Unlocking clears the mark.
- **Idle warning.** One minute before the lock, `shell.js` opens "Are you still there?". **Stay signed in** POSTs
  to `/accounts/session/keepalive/` (CSRF, `no-store`, 204), which counts as activity. Esc does not extend the
  session. Nothing else calls the keepalive, so a forgotten tab still locks.
- **Concealment with JS.** The browser's deadline is the last page load or keepalive in any tab plus 15 minutes,
  shared through `localStorage` (a timestamp only). At the deadline the page content is hidden at once and
  replaced by the lock page. A page restored from the back/forward cache is checked again.
- **Without JS** nothing is hidden on screen: the page stays visible until the next click, which goes to the
  lock page. Typing without sending a request isn't activity to the server either. The workstation's own
  screen lock is the backstop; we don't claim more than this.
- **Help** (`/help/`) stays reachable while locked and doesn't count as activity.

**Enke might ask why unlocking does not extend the session.** Only the
last-activity timestamp is refreshed. The verified sign-in's starting
timestamp keeps the same 12-hour deadline.

## Manual acceptance

1. As a Nurse or Provider with MFA, open a synthetic patient chart or the
   patient search page. Leave it idle for 15 minutes. Reload the page and
   verify that the lock screen shows the staff identity and no patient
   data.
2. Try an incorrect password. Verify the session stays locked and a
   `SignInFailed` event appears. Enter the correct password and confirm
   return to the original page, with a `SignIn / SessionUnlock` event.
3. Verify that an idle search POST was discarded. With the session older
   than 12 hours, verify that accessing the same path requires the usual
   password and MFA challenge. Confirm that a newly provisioned employee
   still must change the initial password and enroll in MFA.
