#!/usr/bin/env bash
# Build the local database in the order the design requires. Safe to run again.
#
#   ./scripts/setup_local.sh                          build or update db_lab2
#   ./scripts/setup_local.sh db_lab2_test             build or update the disposable test database
#   ./scripts/setup_local.sh db_lab2_test --reset     drop db_lab2_test first (no other database)
#
# DB_PORT points the script at another local server; 1433 (the default) is the compose container.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

export DB_NAME="${1:-db_lab2}"
RESET="${2:-}"
[[ "$DB_NAME" =~ ^db_lab2(_[a-z0-9]+)?$ ]] || { echo "Database name must be db_lab2 or db_lab2_<suffix>" >&2; exit 1; }
if [ -n "$RESET" ]; then
  [ "$RESET" = "--reset" ] || { echo "Unknown option: $RESET" >&2; exit 1; }
  [ "$DB_NAME" = "db_lab2_test" ] || { echo "--reset is allowed only for db_lab2_test" >&2; exit 1; }
fi
PY="$ROOT/.venv/bin/python"
export DB_PORT="${DB_PORT:-1433}"

step() { printf '\n== %s\n' "$*"; }
as_admin()  { local db="$1" file="$2"; sql sa MSSQL_SA_PASSWORD -d "$db" -i "$file"; }
as_deploy() { sql deploy DB_DEPLOY_PASSWORD -d "$DB_NAME" -i "$1"; }
manage() {
  ( cd "$ROOT/app" && DJANGO_SETTINGS_MODULE=config.settings.migration_local \
      PYTHONDONTWRITEBYTECODE=1 "$PY" manage.py "$@" )
}

step "Server"
if [ "$DB_PORT" = "1433" ]; then "$ROOT/scripts/start_sql.sh"; else wait_for_sql; fi

if [ "$RESET" = "--reset" ]; then
  step "Drop db_lab2_test"
  sql sa MSSQL_SA_PASSWORD -d master -Q "IF DB_ID('db_lab2_test') IS NOT NULL BEGIN ALTER DATABASE db_lab2_test SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE db_lab2_test; END"
fi

step "Database, schemas, users ($DB_NAME)"
as_admin master "$ROOT/database/00_server_local.sql"
as_admin master "$ROOT/database/01_database.sql"
as_admin "$DB_NAME" "$ROOT/database/02_schemas.sql"
as_admin "$DB_NAME" "$ROOT/database/03_principals.sql"

step "Django migrations (as deploy, into web)"
manage migrate --database=deploy -v 1

step "Synthetic staff accounts"
manage seed_staff

step "Tables, procedures, grants, seed data"
shopt -s nullglob
for file in "$ROOT"/database/[1-6][0-9]_*.sql; do
  echo "$(basename "$file")"
  as_deploy "$file"
done

# Tests write permanent rows, so they run only in the disposable database. Any failure stops the setup.
if [ "$DB_NAME" = "db_lab2_test" ]; then
  step "Tests"
  results=$(mktemp)
  trap 'rm -f "$results"' EXIT
  (
    unset DB_DEPLOY_PASSWORD MSSQL_SA_PASSWORD
    DJANGO_SETTINGS_MODULE=config.settings.local \
      PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/app/tests/check_signin.py"
  ) | tee "$results"
  DJANGO_SETTINGS_MODULE=config.settings.validation_local \
    PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/app/tests/check_patient_search.py" | tee -a "$results"
  for file in "$ROOT"/database/tests/t[0-9][0-9]_*.sql; do
    # As sa, because the permission tests impersonate other users.
    out=$(sql sa MSSQL_SA_PASSWORD -d "$DB_NAME" -i "$file") || { printf '%s\n' "$out"; exit 1; }
    printf '%s\n' "$out" >>"$results"
    printf '%s\n' "$out" | grep -E -A1 '^(PASS|FAIL|Msg)' | grep -E '^(PASS|FAIL|Msg)|^Cannot' || true
  done
  DJANGO_SETTINGS_MODULE=config.settings.validation_local \
    PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/app/tests/check_api.py" | tee -a "$results"
  DJANGO_SETTINGS_MODULE=config.settings.validation_local \
    PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/app/tests/check_front_desk.py" | tee -a "$results"
  DJANGO_SETTINGS_MODULE=config.settings.validation_local \
    PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/app/tests/check_front_desk_corrections.py" | tee -a "$results"
  DJANGO_SETTINGS_MODULE=config.settings.validation_local \
    PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/app/tests/check_registration.py" | tee -a "$results"
  DJANGO_SETTINGS_MODULE=config.settings.validation_local \
    PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/app/tests/check_performance.py" | tee -a "$results"
  DJANGO_SETTINGS_MODULE=config.settings.validation_local \
    PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/app/tests/check_staff_admin.py" | tee -a "$results"
  DJANGO_SETTINGS_MODULE=config.settings.validation_local \
    PYTHONDONTWRITEBYTECODE=1 "$PY" "$ROOT/app/tests/check_practice_settings.py" | tee -a "$results"
  # NFR-09: the server refuses unencrypted clients and every settings alias asks for encryption.
  "$PY" "$ROOT/app/tests/check_transport_encryption.py" | tee -a "$results"
  if grep -q '^FAIL' "$results"; then echo "TESTS FAILED" >&2; exit 1; fi
  echo "TESTS: $(grep -c '^PASS' "$results") passed, 0 failed"
fi

printf '\nSetup finished: %s\n' "$DB_NAME"
