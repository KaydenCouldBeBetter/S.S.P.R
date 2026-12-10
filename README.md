# DB Lab 2: secure patient records for primary care (CISY 8503)

A SQL Server database and Django web app for small primary-care practices, designed to support
HIPAA Security Rule safeguards. Synthetic data only.

**Status:** Sprint 2 built and merged; hand acceptance by role and final approval are open. Requirements approval was recorded Dec 6.

## Quick start (Fedora, x86-64)

Prerequisites (one time):

```bash
curl -fsSLO https://packages.microsoft.com/config/rhel/10/packages-microsoft-prod.rpm
sudo dnf install -y ./packages-microsoft-prod.rpm && rm packages-microsoft-prod.rpm
sudo ACCEPT_EULA=Y dnf install -y msodbcsql18 mssql-tools18 unixODBC-devel python3.13 python3-pip podman
systemctl --user enable --now podman.socket   # used by `podman compose`
```

Then:

```bash
python3.13 -m venv .venv && .venv/bin/pip install -r app/requirements.txt
python3 scripts/make_env.py        # random local passwords into .env (gitignored)
./scripts/setup_local.sh           # build db_lab2: schema, roles, procedures, synthetic data
./scripts/setup_local.sh db_lab2_test --reset   # disposable test database; runs all tests
./scripts/verify_empty_server.sh   # the same on a temporary, empty server, twice
./scripts/start_sql.sh             # SQL Server 2025 on 127.0.0.1:1433
./scripts/spike/run_spike.sh       # environment checks C to M
./scripts/spike/check_container.sh # checks A and B (restart cycles; pass a count, default 20)
```

`podman compose down` stops the database and keeps its data. Adding `-v` deletes the data.

## Layout

| Path | Contents |
|---|---|
| `database/` | Numbered T-SQL scripts (Sprint 1) and their tests |
| `app/` | Django project (Sprint 2); `requirements.txt` is pinned |
| `scripts/` | Setup helpers and the environment spike |
| `docs/` | Cover page, ADR, spike report, user guides |
| `docs/project/` | Requirements, design, status log and course documents |
