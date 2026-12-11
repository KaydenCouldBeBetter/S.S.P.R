# Contributing

DB Lab 2 is individual coursework for CISY 8503. Kayden Streiff owns every decision on scope, roles,
reports and stack. Changes from anyone else, including AI coding agents, follow the rules below and are
merged only with Kayden's approval. Agents also follow [AGENTS.md](AGENTS.md) and `.claude/rules/`.

## Ground rules

- **Synthetic data only.** No real patient or staff information in code, seed data, fixtures, logs,
  issues or screenshots.
- **No secrets in files.** Use `.env` locally (created by `scripts/make_env.py`, gitignored) and App
  Service settings in Azure.
- **Wording.** Say "designed to support HIPAA Security Rule safeguards". Never claim the system is "HIPAA
  compliant" or "certified".
- **Data access** goes only through parameterized stored procedures. No SQL built from strings.
- **Runtime database users** get `EXECUTE` only. No `DELETE` grants outside the `web` schema.
- **Every `api` and `rpt` procedure** takes `@ActingUserId`, checks the user and role, refuses to run
  inside a caller's transaction, and writes its audit row as `database/README.md` describes.
- **No patient data** in URLs, logs, error messages or audit `Detail`. Never log search terms.
- **Scripts** are numbered, re-runnable and complete.
- **HIPAA safeguards are never cut for schedule.**

## Workflow

1. **Branch from `main`** with a short-lived branch named for the work, for example
   `sprint2/password-reset`, `fix/csrf-referrer` or `docs/readme-refresh`. `main` stays runnable.
2. **One story or database contract at a time.** Before coding, write down the story, the roles, the
   procedure and result-set contract, the expected denials and audit behavior, and the acceptance checks.
3. **Validate the layer you changed.** For anything touching SQL or its Django contract, run the
   disposable suite: `./scripts/setup_local.sh db_lab2_test --reset`. For application stories, also do a
   by-hand check with the affected roles. Record the ref, command and result in
   [docs/test-log.md](docs/test-log.md), and mark anything not yet run.
4. **Update the docs in the same change.** If the story changes setup, configuration, a procedure
   contract, a page or a safeguard, update the README, `database/README.md`, the feature document in
   `docs/` or the user guide to match.
5. **Open a pull request** to `main`. Permission, audit, authentication and migration changes get an
   independent review before merge.

## Definition of Done

A story is done only when all of these hold (from the Sprint 0 plan):

1. Every acceptance criterion passes, checked by hand and recorded in the test log with the date.
2. The view checks the role on the server, the database grant matches the access matrix, and at least
   one denial is tested.
3. Any read or change of patient data writes an audit row, and the row has been seen in the table.
4. Input is checked in the browser and again on the server, and database constraints back both up.
5. Data access goes through stored procedures called with parameters.
6. URLs carry only internal IDs; logs and error pages show no patient data; no secret is in the
   repository.
7. Its HIPAA provision is cited in the traceability matrix with the design element and test.
8. The data dictionary, README or user guide is updated if the story changed them.
9. Kayden can walk through the code and answer the likely question from Prof. Enke.

## Commits

- Commit and push only when Kayden asks. A request to commit is not a request to push.
- Before every commit: read `git status` and the diff, stage only files that belong to the change,
  confirm no value from `.env` appears in any staged file, and `git grep` for hard-coded passwords or
  connection strings.
- One logical change per commit. Messages are one imperative line, under 60 characters, for example
  `Add patient search procedure (US-07)`. Add a short body only when the reason isn't obvious or
  something is untested.
- No `Co-Authored-By` or other AI attribution lines.
- Never rewrite pushed history (force push, rebase, amend) unless Kayden names that action.

**Never commit** `.env`, passwords, keys, tokens, connection strings with secrets, database backups
(`*.bak`), `.venv/`, logs, or anything containing real personal or health information. If a secret is
committed, stop and tell Kayden: it must be rotated, and deleting the file isn't enough.

## Reporting problems

Use GitHub issues for bugs and questions. Report security vulnerabilities privately as described in
[SECURITY.md](SECURITY.md).
