# Working in this codebase as an agent

## Start of a session

1. Read `docs/project/AGENTS.md`, then `docs/project/status/db-lab-2-status.md` (the source of truth), when available. If the local bundle is missing, use the checked-in README, ADR and branch test evidence, and flag any approval or acceptance status you cannot verify.
2. For design questions, in `docs/project/design-docs/`: `05-database-design-v1.md`, `04b-sprint-0-plan.md`
   and `02-requirements-spec-v1.md`.
3. If documents disagree, trust the status log and tell Kayden about the conflict.
4. `docs/project/` is the working copy. The `../Docs` folder is the original Dec 2 bundle; don't update both.
   `AGENTS.md` predates the repo: where it differs from these rules (the missing spike kit, agents not
   running commands on this machine, the `DELETE` wording), these rules apply.

## How to work

- For a new phase or sizable task: read, ask the questions that matter, research, present a plan,
  and wait for the go-ahead.
- Do exactly what was asked. If a request is unclear and a wrong guess would remove or publish something, ask.
- Scope, roles, reports, trade-offs and stack changes are Kayden's decisions. Give options and a recommendation.
- Kayden runs anything needing `sudo`. Ask before using Azure, GitHub or any other outside service.
- This machine runs other projects' containers. Touch only resources named `db-lab-2*`.
- Ask before deleting data, including `podman compose down -v` and dropping any database other than
  the disposable `db_spike`.

## Hard rules

- Synthetic data only.
- No secrets in files. Use `.env` locally and App Service settings in Azure.
- Never claim "HIPAA compliant" or "certified". Say "designed to support HIPAA Security Rule safeguards".
- No patient data in URLs, logs, error messages or audit `Detail`. Never log search terms.
- Data access only through parameterized stored procedures. No SQL built from strings.
- Runtime users get `EXECUTE` only. No `DELETE` grants outside the `web` schema (Django sessions need it there).
  The audit tables are append-only ledger tables.
- Every `api` and `rpt` procedure takes `@ActingUserId`, checks the user and role, and refuses to run
  inside a caller's transaction. Audit before the operation where possible. When an audit row needs a
  generated ID or result count, write it after that step in the same transaction. Commit before
  returning audited read results.
- Scripts are re-runnable and numbered. Files are complete, with no `...` placeholders.
- HIPAA safeguards are never cut for schedule.

## Finishing work

- Verify before reporting. State what passed, what failed and what wasn't tested.
- For each significant script or module, add a short note: what it does, why this approach, and one question
  Prof. Enke might ask. Kayden must be able to explain all of it.
- A story is done only when it meets the Definition of Done in the Sprint 0 plan.
- Update the status log with decisions, who made them, and next steps.
