---
name: db-lab-sql-verification
description: Verify DB Lab 2 SQL Server setup, numbered T-SQL changes, role grants, temporal history, ledger behavior, and clean builds on the lab's disposable database.
---

# Verify DB Lab 2 SQL Server changes

Read the repository agent rules and the database README at the ref under test. Record the ref, test host, and applicable requirements. Use the access matrix and design if available and record any gaps.

- On the scaffold, use the environment spike scripts for driver, container and SQL feature checks. Check their output for failure markers and warnings even when the exit status is zero.
- On Sprint 1 or later, use `./scripts/setup_local.sh db_lab2_test` for the disposable SQL and Django integration suites. Run `./scripts/verify_empty_server.sh` when the change calls for clean-build or rerun evidence. Check the current script's resource names and cleanup behavior before starting. Follow the repository rules for destructive actions.
- Use the supported Fedora/Podman environment with SQL Server and ODBC versions recorded in the branch documentation. Coordinate test runs that share a database, port or container name. A separate Git worktree shares host resources.
- For changed procedures or grants, inspect success and denial behavior across affected roles, direct table access, and durable denial audits. Check temporal history, stale writes, and ledger behavior where the diff affects them. Use the existing suites and synthetic inputs.
- For schema changes, check both clean setup and the intended upgrade path. Object-exists guards can leave an existing schema unchanged.

Report the exact command, ref, pass/fail evidence, and unverified checks. If the runtime is unavailable, record static checks and cite historical runs with their original ref and environment. Keep test output free of secrets and patient data.
