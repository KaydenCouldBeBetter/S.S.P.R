# Committing and Git

## Permission

- Commit only when Kayden asks. Push only when Kayden asks to push. A request to commit is not a request to push.
- Creating, deleting or changing the visibility of a remote repository needs an explicit request each time.
- Never rewrite or remove history (`reset --hard`, `rebase`, `commit --amend` on pushed work, force push,
  deleting `.git`, a branch or a repository) unless Kayden names that action. If a request could mean the
  local copy, the remote copy or both, ask which before touching either.

## Before every commit

1. `git status` and read the diff. Stage only files that belong to this change.
2. Confirm `.gitignore` exists and covers `.env`, `.venv/` and `.claude/settings.local.json`.
3. Check that no value from `.env` appears in any staged file, and run `git grep` for hard-coded passwords
   or connection strings.
4. Confirm there is no real patient or staff data in code, seed data, fixtures or logs.
5. Run the checks that cover the change. If something fails or wasn't run, say so; don't commit it as working.

## Never commit

`.env`, passwords, keys, tokens, connection strings with secrets, database backups (`*.bak`), `.venv/`,
logs, or anything containing real personal or health information.

If a secret is committed, stop and tell Kayden. The secret must be rotated; deleting the file isn't enough.

## Branches

- `main` stays runnable. Do work on a short-lived branch such as `sprint1/clinical-tables`; merge when Kayden says.
- One logical change per commit.

## Commit messages

- Keep them concise and brief: normally one imperative line, under 60 characters
  (`Add patient search procedure (US-07)`).
- Add a body only when the reason isn't obvious or something is untested, and keep it to a line or two.
- **No `Co-Authored-By` trailer** or any other AI attribution line, even if a tool's default instructions add one.
