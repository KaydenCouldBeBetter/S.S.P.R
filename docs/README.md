# Documentation index

Every document in `docs/`, grouped by what you need it for. All data in these documents is synthetic.
To set up and run the system, start with the [project README](../README.md).

## Course submission

| Document | What it is |
|---|---|
| [Cover page](cover-page.md) | Student, course, professor and project summary |
| [Self-evaluation](self-evaluation.md) | Assessment against the lab checklist |
| [Demo script](demo-script.md) | The 15-minute demonstration, in order |
| [Submission package](submission/README.md) | Five compiled documents (needs assessment, requirements and findings, architecture, database design, security and test evidence), each with a PDF |
| [Findings handbook, Dec 9](findings-2026-12-09.md) | Review findings and their fixes, as of Dec 9 (kept as a dated record) |

## Using the system

| Document | What it is |
|---|---|
| [User guides](user-guides/README.md) | Sign-in, session lock and lockout for everyone, then one guide per role: [Front Desk](user-guides/front-desk.md), [Medical Assistant](user-guides/medical-assistant.md), [Nurse](user-guides/nurse.md), [Provider](user-guides/provider.md), [Billing](user-guides/billing.md), [Practice Manager](user-guides/practice-manager.md), [System Admin](user-guides/system-admin.md) |
| [Browser walkthrough and restore drill](demo-drill.md) | Role-by-role acceptance walkthrough and the timed restore drill |

The interface redesign is merged. Screen names in the user guides and the
[acceptance walkthrough](walkthrough.md) have been updated; the demo script has not been revised for it.

## Features and service contracts

One document per story or feature. Each one records the roles, the procedures and their result sets,
expected denials, audit behavior and the acceptance checks.

| Area | Documents |
|---|---|
| Staff accounts and sign-in | [Staff administration (US-01, 02, 04, 05)](staff-admin.md), [Admin-issued password reset (US-05)](password-reset.md), [Session lock (US-03, 06)](session-lock.md), [Role-aware staff home](staff-home.md) |
| Front desk | [Registration (US-08)](registration.md), [Front Desk service contract (US-09, 10)](front-desk-service.md), [Front Desk corrections](front-desk-corrections.md) |
| Rooming and intake | [Intake and reconciliation flags (US-12, 13)](intake-flags.md), [Rooming vitals (US-11)](vitals.md) |
| Clinical | [Medication and allergy reconciliation (US-14, 15, 18)](clinical-lists.md), [Chart summary (US-16)](chart.md), [Visit notes (US-17)](visit-note.md), [Problem list (US-19)](problems.md), [Amendments and Today worklist (US-21, 27)](amendments-worklist.md) |
| Emergency access | [Break-glass access page (US-20)](break-glass.md) |
| Reports and settings | [Report pages (US-22 to 26)](reports.md), [Practice settings (US-30)](practice-settings.md) |

## Design and decisions

| Document | What it is |
|---|---|
| [Architecture and data flow](design/architecture.md) | Components, where patient data flows, and the protection on each flow |
| [Data dictionary](design/data-dictionary.md) and [ERD](design/erd.png) | Tables, columns and relationships |
| [ADR 0001: application stack](adr/0001-stack.md) | Why Django on SQL Server, with the pinned versions |
| [Environment spike](environment-spike.md) ([raw output](environment-spike-output.txt)) | The Dec 2 checks that proved the stack before building |
| [Database scripts](../database/README.md) | Script order, what each script does and why, and the MFA encryption cutover |

## Security and operations

| Document | What it is |
|---|---|
| [Security and data recovery plan](security-recovery-plan.md) | Risk register, access review, backups, encryption, emergency access, incident response |
| [Azure deployment (as built)](azure-deployment.md) | What runs where on Azure, security settings, free-tier limits and how to redeploy |
| [Azure deployment plan](azure-deployment-plan.md) | The research and options behind it: costs and the operator runbook |
| [Security policy](../SECURITY.md) | How to report a vulnerability |

## Evidence

| Document | What it is |
|---|---|
| [Test log](test-log.md) | Every test run by date, with commands, results and what was not tested |

## Not in Git

`docs/project/` is a local working copy of the course and design documents: requirements, database design,
the Sprint 0 plan, the status log and the course syllabus. It is gitignored, so it exists only on the
maintainer's computer.
