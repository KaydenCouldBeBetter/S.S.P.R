# Security policy

DB Lab 2 is coursework for CISY 8503. It is designed to support HIPAA Security Rule safeguards and holds
synthetic data only. It is not deployed for any real practice.

## Supported versions

Only the `main` branch is maintained. Fixes are not backported to older commits or branches.

## Reporting a vulnerability

Report vulnerabilities privately through GitHub:
**Security → Advisories → Report a vulnerability** in this repository
(<https://github.com/KaydenCouldBeBetter/db-lab-2/security/advisories/new>).

Please don't open a public issue or pull request for a vulnerability.

Include:

- what is affected (file, procedure, page or setting) and the commit you tested;
- steps to reproduce, using the synthetic seed data;
- what an attacker could do, and which role they would need.

**Never include real patient or staff information,** passwords, keys or the contents of a `.env` file in
a report. If you found real personal or health information anywhere in this repository, report that the
same way and say so in the title.

## What to expect

This is a single-maintainer course project, so responses are best effort. You can expect an
acknowledgement within a week and, for confirmed issues, a fix on `main` or a documented gap in the
[security and recovery plan](docs/security-recovery-plan.md).

## In scope

- Access-control bypass: one role reaching data or procedures outside its grants.
- Audit gaps: a read, change, refusal or export that leaves no ledger row, or a way to alter one.
- Authentication: sign-in, MFA, lockout, session lock and password reset.
- SQL injection, cross-site request forgery, cross-site scripting.
- Secrets or patient data appearing in URLs, logs, error messages or audit details.
- Backup, restore and encryption-key handling in `scripts/`.

## Known gaps

These are documented trade-offs, not new findings. Details are in the
[security and recovery plan](docs/security-recovery-plan.md):

- Backups, encryption certificates and `.env` sit on the same computer.
- Local web traffic is plain HTTP on the loopback interface.
- Local database clients trust the container's self-signed certificate.
- Hiding an idle page needs JavaScript. Without it the page stays visible until someone navigates; the next
  request to a protected page goes to the lock page (or to sign-in after 12 hours). Typing alone sends no
  request, so it doesn't count as activity
  ([session lock](docs/session-lock.md)).
- Ledger verification is not scheduled, and nothing alerts on suspicious access.
