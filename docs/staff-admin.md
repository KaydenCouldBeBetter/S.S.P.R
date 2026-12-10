# Staff administration (US-01, US-02, US-04, US-05)

System Admin manages staff through Django's `web_app` connection. The
documented web-schema boundary keeps staff password handling in Django.
The same database transaction writes the account mutation and the event
through `audit.usp_LogSecurityEvent`. Billing and the other non-admin roles
receive a 403 with an `AccessDenied/StaffAdmin` event and no patient data.

- **Create** stores an account with one role, a password hash, and the
  first-change flag. The committed account's temporary credential appears
  only in the creation response, which uses `Cache-Control: no-store`.
  Admins can provision accounts ahead of time. The credential expires at
  first successful sign-in, and that session holds the required change.
  Complete the change in the same browser session. If that session ends
  first, the original temporary password cannot start a new one.
- **First sign-in** requires a new password and then MFA before entering
  the app. The password change writes `AccountChanged/StaffPassword` in
  the same transaction as the hash and flag. The session rotates after
  commit. An account with an existing authenticator completes MFA first.
- **Reset password** (US-05) gives an active account, other than the admin's own, a new readable temporary
  password (four words and a number) after a confirmation page. The password expires after 24 hours and the
  account must choose a new password at its next sign-in. Details, limits and acceptance steps are in [password-reset.md](password-reset.md).
- **Disable** sets the existing active flag, time, and acting staff ID.
  The next protected request drops the disabled user's session.
- **Unlock** clears password failure attempts for the selected username and
  records `AccountChanged/StaffUnlock`. The authenticator challenge still
  applies after sign-in.

**Enke might ask what happens when an audit write fails.** The account,
password and lockout changes roll back with their audit records. A failed
creation has no temporary credential to hand off.

HHS leaves the authentication method to the organization’s risk analysis.
OWASP ASVS 6.4.1 allows a randomly generated initial password to expire on
first use. [HHS authentication guidance](https://www.hhs.gov/hipaa/for-professionals/security/guidance/cybersecurity-newsletter-october-2026/index.html)
[OWASP ASVS 6.4.1](https://github.com/OWASP/ASVS/blob/v5.0.0/5.0/en/0x15-V6-Authentication.md#v64-authentication-factor-lifecycle-and-recovery)

## Manual acceptance

1. Sign in as the synthetic System Admin (`itcontract`), complete MFA,
   then select **Create account**. Enter a synthetic name and unique username
   and choose exactly one role. Submit and verify that the private handoff
   displays the temporary password. Returning to the account page must
   leave the password hidden.
2. In a separate session, use the temporary password. A protected URL
   should return to the password change page. Set a different password.
   Verify that patient search requires MFA enrollment, then opens after
   enrollment for a newly created Front Desk account.
3. Make five wrong password attempts for that synthetic staff member.
   In **Accounts**, filter on **Locked**, open the account and confirm
   **Unlock account**. A correct password should reach the MFA challenge.
4. Disable the same account from its account page and confirm. With the
   staff member's browser already signed in, its next protected request
   must return to sign-in. Confirm the creation, password change, unlock,
   and disable ledger events show the expected staff IDs.
5. Sign in separately as synthetic Billing (`sivers`). Opening
   `/accounts/staff/` directly must return 403 and write one minimal
   `AccessDenied/StaffAdmin` event.

The role walkthrough is separate from the automated
`./scripts/setup_local.sh db_lab2_test` results.
