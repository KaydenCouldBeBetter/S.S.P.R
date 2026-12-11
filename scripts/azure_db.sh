#!/usr/bin/env bash
# Build or update the Azure SQL database in the same order as setup_local.sh. Safe to run again.
#
#   AZ_SQL_SERVER=<server> AZ_SQL_ADMIN=<admin> DB_NAME=<database> ./scripts/azure_db.sh
#
# Secrets come from .env.azure (scripts/make_env_azure.py). The server already exists (az sql server create);
# 00_server_local.sql and 01_database.sql are local-only, and Azure SQL has TDE on by default, so 04 is skipped.
# Unlike the local helper, sqlcmd verifies the server certificate here (no -C). Tests are never run here:
# they write permanent ledger rows.
set -euo pipefail
export ENV_FILE="$(cd "$(dirname "$0")/.." && pwd)/.env.azure"
. "$(dirname "$0")/lib.sh"
: "${AZ_SQL_SERVER:?set AZ_SQL_SERVER}" "${AZ_SQL_ADMIN:?set AZ_SQL_ADMIN}" "${DB_NAME:?set DB_NAME}"
export DB_HOST="$AZ_SQL_SERVER.database.windows.net" DB_PORT=1433 DB_NAME
PY="$ROOT/.venv/bin/python"

azure_sql() {  # user, password-variable, sqlcmd args...
  local user="$1" var="$2"; shift 2
  SQLCMDPASSWORD="${!var}" "$SQLCMD" -S "tcp:$DB_HOST,1433" -d "$DB_NAME" -U "$user" -N -b -I -l 60 "$@"
}
step() { printf '\n== %s\n' "$*"; }
manage() {
  ( cd "$ROOT/app" && DJANGO_SETTINGS_MODULE=config.settings.migration PYTHONDONTWRITEBYTECODE=1 "$PY" manage.py "$@" )
}

step "Schemas and users ($DB_NAME on $DB_HOST)"
azure_sql "$AZ_SQL_ADMIN" AZ_SQL_ADMIN_PASSWORD -i "$ROOT/database/02_schemas.sql"
azure_sql "$AZ_SQL_ADMIN" AZ_SQL_ADMIN_PASSWORD -i "$ROOT/database/03_principals.sql"

step "Django migrations (as deploy, into web)"
manage migrate --database=deploy -v 1

step "Synthetic staff accounts"
manage seed_staff

step "Tables, procedures, grants, seed data"
shopt -s nullglob
for file in "$ROOT"/database/[1-6][0-9]_*.sql; do
  echo "$(basename "$file")"
  azure_sql deploy DB_DEPLOY_PASSWORD -i "$file"
done
step "Done: $DB_NAME"
