# Report and staff account screens (spec 08 §9.5, §9.6)

Presentation only. The reports still run the same audited `rpt` procedures with the same filters, and the
staff list still reads the same Django query. Nothing about auditing or who can see what changes.

## Reports (08)

- **One layout for all nine reports.** On the left, the reports this role may run (`reports_for`, the same
  list as the Reports page), with the open report marked. Then the title and its one-line description, the
  filters card, and after a run: the handling notice, "Run Today 9:30 AM by Daniel Okafor", the result
  heading and the table. Below 1024 px the report list sits above the report.
- **Handling notice** ("Contains patient information. Print only what you need…") appears after a run of
  any report whose results name patients. Visit volume (RPT-5) does not show it.
  Security events (RPT-8) shows it to the Practice Manager, whose results name patients and emergency
  reasons, and not to the System Admin, whose results hide them.
- **Blood pressure rows** show the amount over goal as a Warning badge ("sys +28 · dia +6") beside the
  reading, instead of "both above".
- **Printing** still uses the browser's print dialog. Printed pages hide the app bar, the report list, the
  filters and the notice; the first page names the report, who ran it, when, and "Contains patient
  information"; every page shows "Page x of y"; table headers repeat on each page.
- The System Admin's Security events page keeps its own app-bar home, so it has no report list.

## Staff accounts (09)

- Title "Staff accounts" with "N accounts · sorted by last name" and Create account.
- Filters: Name or username, Role, Status, then Apply and Clear. They still travel in a POST body.
- Table: "Last, First" with the username below; role; status badge (Active, Locked out with "until h:mm",
  Disabled, New password needed); authenticator badge (Set up, Not set up); last sign-in on the
  workstation's clock ("Today 8:02 AM"); Manage, or Review lockout for a locked-out account.
- 10 rows per page, with Previous, numbered pages (gaps shown as "…") and Next.

## Deferred (needs a procedure change, Kayden's call)

- A separate server-rendered print view whose request is audited (spec §9.5). Recording "printed" needs a
  new audit event type and a call to `audit.usp_LogSecurityEvent` or a new procedure. Until then the page
  says only that running the report is recorded, never that printing is.
- The run time is the workstation's clock, not the practice time zone (that setting is only readable
  through an audited procedure).

## One question Prof. Enke might ask

*Why doesn't the page say printing is recorded?* Because it isn't: the browser's print dialog never
reaches the server. The audited event is the report run, and the notice says exactly that.
