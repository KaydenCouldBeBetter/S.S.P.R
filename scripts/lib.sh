# Shared helpers. Source this; don't run it.
# Everything after this line handles passwords, so tracing stays off even under "bash -x".
{ set +x; } 2>/dev/null
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT/.env}"  # scripts/check_tde_keys.sh points this at a temporary copy
[ -f "$ENV_FILE" ] || { echo "Missing .env: run python3 scripts/make_env.py" >&2; exit 1; }
set -a; . "$ENV_FILE"; set +a
SQLCMD="${SQLCMD:-/opt/mssql-tools18/bin/sqlcmd}"

# sql <user> <password-variable-name> [sqlcmd args...]
# The password goes through SQLCMDPASSWORD so it never appears in the process list.
# -N encrypts; -C trusts the container's self-signed certificate (local only).
sql() {
  local user="$1" var="$2"; shift 2
  SQLCMDPASSWORD="${!var}" "$SQLCMD" -S "${DB_HOST:-127.0.0.1},${DB_PORT:-1433}" -U "$user" -N -C -b -I "$@"
}

# Ready means every database can be opened, not just that master accepts a sign-in.
wait_for_sql() {
  local i out
  for i in $(seq 1 90); do
    out=$(sql sa MSSQL_SA_PASSWORD -l 2 -h -1 -W -Q "SET NOCOUNT ON; SELECT COUNT(*) FROM sys.databases WHERE state <> 0 OR ISNULL(HAS_DBACCESS(name), 0) = 0" 2>/dev/null) && [ "$out" = "0" ] && return 0
    sleep 2
  done
  echo "SQL Server did not become ready in time" >&2
  return 1
}
