# DB Lab 2 submission package

**Secure Patient Records System for Primary Care**
A SQL Server database and Django web application for a small primary-care practice, with role-based access,
auditing and reports. Designed to support HIPAA Security Rule safeguards.

| | |
|---|---|
| Student | Kayden Streiff |
| Professor | Prof. Evan Enke |
| Course | CISY 8503 Applied Database Management, Alfred State College, Fall 2026 |
| Package date | December 11, 2026 |
| Code | This repository, tag `assignment-submission-2026-12-11` |
| Live demo | https://db-lab-2-demo-2b666b.azurewebsites.net (Azure free tier, synthetic data) |

> **Synthetic data only.** Every patient, visit and staff member is invented. The reference practice,
> Hollow Pine Family Medicine, is fictional. The system is designed to support HIPAA Security Rule safeguards.
> It is not certified, and no software alone makes a practice compliant.

## The five documents

| # | Document | Read it for |
|---|---|---|
| 1 | [Needs Assessment and Project Overview](01-needs-assessment.md) ([PDF](01-needs-assessment.pdf)) | The problem, its root cause, the users, scope, success criteria, and how the assessment changed during the build |
| 2 | [Requirements, Findings and Decisions](02-requirements-findings-decisions.md) ([PDF](02-requirements-findings-decisions.pdf)) | The 30 stories and 20 non-functional requirements, role access, the decision log, review findings and open items |
| 3 | [Architecture and Data Flow](03-architecture.md) ([PDF](03-architecture.pdf)) | Components, request flow, local and Azure deployment, technology choices |
| 4 | [Database Design](04-database-design.md) ([PDF](04-database-design.pdf)) | Tables, the ERD, history, audit, roles and permissions, build order |
| 5 | [Security, Recovery and Test Evidence](05-security-and-test-evidence.md) ([PDF](05-security-and-test-evidence.pdf)) | Safeguards, risk register, backup and restore, emergency access, test results and known gaps |

The checked-in documents under `docs/` stay the detailed references. This package summarizes them and links
to them. The user guides (one per role), the per-feature contracts and the raw test log are the places to go
for detail.

## How the package maps to the course checklist

| Checklist item | Where |
|---|---|
| Needs assessment, with evolutions | Document 1, sections 1.1 to 1.9 |
| Lab self-evaluation | [docs/self-evaluation.md](../self-evaluation.md); open items in document 2, section 2.5 |
| Does it work, and does it meet client needs | Documents 2 and 5; the [test log](../test-log.md) |
| User experience | [User guides](../user-guides/README.md); [walkthrough](../walkthrough.md) |
| Secure coding and security practices | Documents 4 and 5 |
| Appropriate user interface | Document 3; [brand pages](../brand-pages.md) |
| Ready for deployment | Document 3, section 3.5; [Azure deployment](../azure-deployment.md) |
| Demonstration and approval from Prof. Enke | Document 2, section 2.5 (open) |

## What is not finished

I am stating this plainly. Details and owners are in document 2, section 2.5.

- Hand acceptance by role is not recorded. Automated checks passed, and one scripted browser check ran on
  December 9, but I have not walked each role by hand.
- Prof. Enke's demonstration and final approval are pending.
- Transparent data encryption is not yet on for the local database. Azure encrypts at rest by default.
- No independent review of the final diff was run. The dependency scan ran December 11 and found nothing.
- Backups, keys and `.env` live on one computer, with no off-computer copy.
- The timed restore drill and the timed walkthroughs have not been done.

## Conventions

- Diagrams are Mermaid, so they render on GitHub and are drawn into the PDFs. The entity-relationship diagram
  is also exported as an image: [docs/design/erd.png](../design/erd.png).
- Items marked **[confirm]** are drafted from the status log and Git history and need my check.
- Dates are 2026. Times are UTC unless stated.
