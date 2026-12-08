# Role-aware staff home (issue #9)

**What it does.** `/` sends each signed-in role to a page it can use: Front Desk, Medical Assistant, Nurse and Provider
go to patient search; System Admin goes to accounts; Billing and Practice Manager go to the reports index. Until the
reports pages exist, Billing falls back to search and Practice Manager sees a plain "You are signed in" page.
The routing lives in `app/accounts/home.py`; `staff_home` in `app/config/urls.py` only applies it.

**Why this approach.** Search refuses Practice Manager and System Admin and audits that refusal, so the old
"everyone goes to search" redirect wrote an `AccessDenied` event on every manager sign-in. The map names a route
per role, takes the first one that resolves, and never forwards a query string. A test requires every role to have an
entry, so a new role has to be placed on purpose.

**Decision to confirm.** Issue #9 kept Billing on search; the later Wave A home-by-task decision (Dec 6) puts Billing and
Practice Manager on Reports. This follows the later decision and keeps search as Billing's fallback.

**Question Prof. Enke might ask.** Why not let search handle the denial? Because a refusal at sign-in is noise in the
audit log that reviewers would have to filter out, and the person did nothing wrong.

**Checks.** `python app/tests/staff_home_test.py` (10 tests, no database). Manual: sign in as each of the seven roles
and confirm the landing page and that the audit log has no `AccessDenied` row from sign-in.
