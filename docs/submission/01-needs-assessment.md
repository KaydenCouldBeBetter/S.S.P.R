# 1. Needs Assessment and Project Overview

DB Lab 2: Secure Patient Records System for Primary Care  
Kayden Streiff · CISY 8503 Applied Database Management, Alfred State College · Prof. Evan Enke · December 11, 2026

> **Synthetic data only.** Every patient, visit and staff member in this project is invented. The reference
> practice, Hollow Pine Family Medicine, is fictional. The system is designed to support HIPAA Security Rule
> safeguards. It is not certified, and I make no claim that it is HIPAA compliant.

## 1.1 Purpose and method

Small independent primary-care practices need a patient record system that gives every staff member an
individual identity, limits each person to the data their job needs, keeps clinical history, and reports
on demand. This document states that need, traces it to its root cause, and sets the scope and success
criteria the system was built against. Section 1.8 records how the assessment changed while I built.

I built a general product for small practices, not custom software for one office. With no real practice to
interview, I used a simulated scenario: the fictional Hollow Pine Family Medicine, and a day-in-the-life
walkthrough of each staff role (current workflow against target workflow). A 5 Whys analysis and a
symptom-to-cause map separate the underlying problem from its symptoms. Security and privacy requirements
come from the HIPAA Security and Privacy Rules, checked against the regulation text (45 CFR 164.308,
164.312, 164.502 and 164.514). No real patients, staff or interviews were involved.

## 1.2 Target users and reference practice

The system targets single-site primary-care practices with roughly 2 to 5 providers and no in-house IT
staff. Each practice gets its own database, and practice details are configuration, not code.

Hollow Pine is a fictional practice in rural western New York with about 4,500 active patients and 70 to 80
visits a day. Like most small practices (95% of office-based physicians used an EHR in 2024, per ONC), it
already runs a certified EHR: a client-server product licensed in 2013, installed on an office server and
maintained by a part-time IT contractor.

| Role | Hollow Pine staff | How the role touches patient data |
|---|---|---|
| Provider | 2 physicians, 1 nurse practitioner | Reads all clinical data; writes diagnoses, medications, plans and visit notes |
| Nurse (RN) | 1 registered nurse | Reads clinical data; reconciles medications and allergies; writes vitals |
| Medical Assistant | 3 medical assistants | Reads the clinical summary; writes vitals and intake; flags medication discrepancies |
| Front Desk | 2 front-desk staff | Reads and writes demographics, contact and insurance; no clinical data |
| Billing | 1 billing specialist | Reads demographics, insurance, and encounter dates and codes; no notes |
| Practice Manager | 1 practice manager | Runs aggregate reports and reviews the access log; rarely opens a chart |
| System Admin | Part-time IT contractor, about 4 hours a month | Manages accounts and backups; no access to patient records |

Patients are data subjects only. They have no login.

## 1.3 Current state

Hollow Pine's EHR has the right controls on paper. In daily use they are switched off, worked around or
never checked.

- Automatic logoff was disabled after it signed clinicians out mid-visit, so front-desk and rooming PCs stay
  signed in under whoever logged on first.
- The audit log exists, but nobody has ever run it. A former medical assistant's account was still active two
  months after she left.
- Medication lists are often out of date, same-name families end up with duplicate charts, and the built-in
  reports are hard to use.
- Nightly backups go to a storage device on the same network and have never been restored.

| Workflow | Current day | Target day |
|---|---|---|
| Check-in (Front Desk) | Station left signed in under another person's account; last-name search returns duplicate charts; address changes recorded under whoever is signed in | Personal sign-in; search by name and birth date with a duplicate warning; demographics and insurance edited in place, each change logged |
| Rooming (MA, then RN) | Vitals entered under the shared station login; medication list review often skipped because the list is unreliable; discrepancies passed on sticky notes | MA enters vitals straight into the encounter with range checks and flags discrepancies; RN reconciles and marks the list reviewed |
| Visit (Provider) | Several screens to assemble medications, allergies and problems; dose history buried in old notes | One patient summary; a dose change keeps the old value with date, user and reason |
| Billing | Exports the day's visits from the EHR's report module and fixes missing diagnosis codes by hand | Daily encounter list with diagnosis codes, plus a list of encounters missing codes |
| Month end (Practice Manager) | About a day rebuilding visit counts in Excel; audit log never reviewed; nobody can answer "who opened this chart?" | Visit-volume reports on demand; access log review by patient or by user |

## 1.4 Gap analysis

The largest gaps are not missing features. They are controls that are switched off, never used, or never
verified.

| Capability | Current | Desired | Gap |
|---|---|---|---|
| Identity | Stations left signed in and shared | One person per session, quick to switch, multi-factor sign-in | Signing in is too slow, so it is skipped |
| Access control | Broad default roles; front desk can open clinical notes | Role-based, minimum necessary | Roles never tailored after installation |
| Account lifecycle | Former MA active two months after leaving | Disabled on the last day, and logged | No offboarding step tied to accounts |
| Clinical history | Dose history buried in old notes | Every change kept and shown in one place | History exists but is not surfaced |
| Auditing | Log exists, never reviewed | Built-in audit review reports for the Practice Manager | Review needs IT skills; no owner |
| Data integrity | Duplicate charts; stale medication lists | Duplicate warning at registration; reconciliation stamp | No checks at entry |
| Reporting | Hard-to-use module; manual Excel | Role-based reports on demand | Reports not usable by non-technical staff |
| Recovery | Nightly backup on the same network, never restored | Separate, tested backups with defined RPO and RTO | Untested and exposed to ransomware |
| Maintenance | Server patched by a contractor about 4 hours a month | Little IT work; scripted setup | Upkeep exceeds the practice's IT capacity |

## 1.5 Root cause

Security controls in small-practice record systems depend on IT administration these practices cannot
provide, and the controls cost staff time. Staff switch them off or work around them, and nobody reviews or
tests what remains. Moving to another EHR built the same way would repeat the problem.

```mermaid
flowchart TB
  S["Symptom: nobody can tell who viewed<br/>or changed a chart"]
  W1["1. Staff share stations that stay signed in"]
  W2["2. Automatic logoff was disabled: signing back in<br/>took too long in the middle of a visit"]
  W3["3. Sign-in, roles and audit tools were configured once<br/>at installation and never tuned"]
  W4["4. The only IT support is a contractor with about<br/>4 hours a month; no staff member owns security"]
  W5["5. Root cause: small-practice systems leave security<br/>administration to the practice instead of shipping safe<br/>defaults and review tools non-technical staff can use"]
  S --> W1 --> W2 --> W3 --> W4 --> W5
```

Every reported symptom traces to the same cause:

| Symptom | Category | Traces to |
|---|---|---|
| Shared, signed-in stations; no record of who viewed a chart | People, Technology | Slow re-sign-in; automatic logoff disabled |
| Former employee still had access | Process | No offboarding step tied to accounts; no access review |
| Audit log never reviewed | Process | Review tools need IT skills; no owner |
| Stale medication lists; buried dose history | Data, Technology | History not surfaced; no reconciliation step |
| Duplicate charts | Process | No duplicate check at registration |
| Manual monthly reports | Technology | Reports not usable by non-technical staff |
| Untested backups on the same network | Process, Technology | Backups depend on the contractor; no recovery objective or test |

## 1.6 What the solution has to do

The design answers the root cause directly: safe behavior is the default and costs staff less time than
working around it.

| Root-cause element | Design response |
|---|---|
| Re-signing in is slow, so logoff gets disabled | A 15-minute idle lock that asks for the password only, inside a 12-hour session; the authenticator code is asked again only after 12 hours |
| Roles never tailored | Seven fixed roles, enforced by database grants as well as by the application |
| No offboarding step | System Admin disables an account in one action; its open session ends on the next request; the change is audited |
| Audit log never reviewed | Nine built-in reports, including access logs by patient and by user, written for the Practice Manager |
| History not surfaced | Temporal history on clinical tables, shown on the chart as dose history and corrections |
| No check at entry | Duplicate warning at registration, and a reconciliation review stamp on medication and allergy lists |
| Untested backups | Encrypted backups every 30 minutes and a scripted point-in-time restore drill |
| Too much IT work | Numbered, re-runnable setup scripts, so a new practice database builds from an empty server |

## 1.7 Success criteria

| # | Criterion | How it is verified |
|---|---|---|
| SC1 | Every person has one account with one role | Every audit entry names one person |
| SC2 | Each role sees only its data | Every cell of the access matrix tested by execution |
| SC3 | Clinical changes keep their history | A medication dose change returns every version with user, time and reason |
| SC4 | Every chart view and change is audited | Each view and change produces one audit entry |
| SC5 | The audit log cannot be altered | Update and delete attempts fail for every role, System Admin included |
| SC6 | Data is encrypted at rest and in transit | Database settings; HTTPS redirect; database connection requires encryption |
| SC7 | Sessions and sign-ins are protected | Password plus authenticator code; 15-minute idle lock; lockout after 5 failures |
| SC8 | Reports run on demand | Each report returns in under 5 seconds on the synthetic data |
| SC9 | A patient's record can be produced on request | Export in under 1 minute, audited |
| SC10 | Data is recoverable | One documented point-in-time restore; RPO 1 hour or less, RTO 4 hours or less |
| SC11 | Routine tasks stay fast | Check-in edit and vitals entry each under 1 minute |
| SC12 | No open high-severity security findings | Security sweep |
| SC13 | A new practice can be set up quickly | Scripts build a practice database in under 30 minutes |

Where each criterion stands is in [document 5](05-security-and-test-evidence.md#53-test-evidence).

## 1.8 Scope, assumptions and constraints

**In scope:** demographics, contact and insurance; encounters with vitals, notes and diagnosis codes;
medications, allergies and problem list with full history and appended corrections; seven roles with access
control in the application and in the database; individual accounts with multi-factor sign-in, lockout,
session timeout and emergency (break-glass) access; an append-only audit log; encryption at rest and in
transit; role-based reports including audit review; patient record export; backup with a tested restore;
setup scripts with synthetic seed data.

**Out of scope:** patient portal or any patient login; appointment scheduling; insurance claim submission;
e-prescribing, lab and imaging interfaces, HL7 and FHIR; access for outside specialists; multi-tenant
hosting; scanned documents; migration of real legacy data; and the practice's own HIPAA program (policies,
training, sanctions, physical security, business associate agreements), which stays the practice's
responsibility.

**Constraints**

- **Time:** about seven working days. Requirements approval was planned for December 3; the demonstration
  was targeted for December 10, ahead of the last class day.
- **Budget:** no cost beyond Azure student credit. The final Azure deployment runs on free tiers.
- **Data:** synthetic only, but designed as if real.
- **Platform:** Microsoft SQL Server is required by the lab.
- **Users:** staff have basic computer skills, so routine tasks must not cost more effort than today.

## 1.9 How the needs assessment evolved

The checklist asks for evolutions of the needs assessment. Version 1 (December 2) stayed the basis for the
whole build. The root cause, the gap analysis and the success criteria did not change. Several decisions did
change what I built, and I list them here.

*Draft from the status log and Git history. Items marked **[confirm]** need Kayden's check before submission.*

| Date | Change | Why | Effect on the build |
|---|---|---|---|
| Dec 2 | Reference practice moved from an Access file to a certified EHR | Matches the realistic majority of small practices (ONC 2024) | Rewrote current state, gap and root cause |
| Dec 2 | Multi-factor sign-in made required | Stronger authentication for a system holding health data | Authenticator code for every account (US-06) |
| Dec 2 | Four database decisions accepted (D1 to D4): temporal tables, one database user per role, Django-owned accounts table, minimum identifiers | Recommended options in the database design | Shape of the whole schema; see [document 4](04-database-design.md) |
| Dec 2 | Sprint 1 decisions D5 to D10: no email column, entries in error instead of deletes, only Front Desk opens an encounter, provider take-over with a reason, rowversion for stale saves | Minimum necessary data and no hard deletes | Procedure contracts and tests |
| Dec 3 to 6 | Requirements approval recorded **[confirm date: status log says Dec 6]** | Gate before building the web application | Sprint 2 started |
| Dec 6 | Session lock decided: password-only re-authentication after 15 idle minutes inside a 12-hour session, no trust-this-browser cookie | NIST SP 800-63B-4 re-authentication; US-03 and US-06 in tension as written | New session-lock feature and settings |
| Dec 6 | Interface designed in Figma by four waves (accounts, registration and check-in, chart, reports) | Review each area before building it | Shared S.S.P.R layout across all staff pages |
| Dec 6 | Front Desk gets a date-of-birth or sex correction and a cancel-check-in action | Found while reviewing Wave B | Two new procedures, with history preserved |
| Dec 6 | Chart URLs and report offers use opaque per-session handles | Keep patient identifiers out of URLs (NFR-12) | Patient handle layer in the application |
| Dec 9 | Review findings F1 to F11 raised and worked through | A browser check showed forms failing even though automated tests passed | See [document 2](02-requirements-findings-decisions.md#24-review-findings) |
| Dec 9 | US-05 password reset and US-20 break-glass page were not yet built; both built afterwards | Stated as gaps, then closed | Pages and tests added |
| Dec 11 | Azure deployment built on free tiers | Needed to show "ready for deployment"; local setup stays as fallback | App Service and Azure SQL; see [document 3](03-architecture.md#35-deployment) |

One lesson changed how I would run the next project. Every automated form test passed while every form failed
in a real browser, because the test client sends no `Origin` header. Checking one real browser early would
have found it on day one.

## 1.10 Sources

- 45 CFR 164.308 (administrative safeguards), 164.312 (technical safeguards), 164.502(b) and 164.514(d)
  (minimum necessary), 164.524 (access to records), 164.526 (amendments)
- ONC, certified EHR adoption among office-based physicians, 2024
- NIST SP 800-63B-4, digital identity guidelines (authentication and session re-authentication)
- Project records: needs assessment v1, requirements specification v1, database design v1 (December 2, 2026)
