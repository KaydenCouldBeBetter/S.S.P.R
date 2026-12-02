#!/usr/bin/env bash
# Checks C to L with pyodbc, then repeated with mssql-python (check M).
# Needs: .env, .venv, and the container (started automatically).
set -euo pipefail
. "$(dirname "$0")/../lib.sh"
HERE="$ROOT/scripts/spike"
PY="$ROOT/.venv/bin/python"
"$ROOT/scripts/start_sql.sh" >/dev/null

pass() {
  local driver="$1"
  echo "=== driver: ${driver:-pyodbc} ==="
  export SPIKE_PYTHON_DRIVER="$driver"
  sql sa MSSQL_SA_PASSWORD -d master -i "$HERE/00_spike_setup.sql"
  ( cd "$HERE/django_spike"
    PYTHONDONTWRITEBYTECODE=1 "$PY" -m django migrate --database=deploy --settings=settings --pythonpath=. -v 0
    PYTHONDONTWRITEBYTECODE=1 "$PY" spike_django.py seed )
  sql deploy DB_DEPLOY_PASSWORD -d db_spike -i "$HERE/01_spike_objects.sql"
  sql sa MSSQL_SA_PASSWORD -d db_spike -i "$HERE/02_spike_checks.sql"
  ( cd "$HERE/django_spike"; PYTHONDONTWRITEBYTECODE=1 "$PY" spike_django.py check )
}

out=$(mktemp)
trap 'rm -f "$out"' EXIT
status=0
pass "" 2>&1 | tee "$out" || status=1
if [ "$status" = 0 ] && ! grep -q '^FAIL' "$out"; then echo "RESULT pyodbc: all checks passed"; else echo "RESULT pyodbc: FAILURES"; status=1; fi
m=0
pass "mssql_python" 2>&1 | tee "$out" || m=1
if [ "$m" = 0 ] && ! grep -q '^FAIL' "$out"; then echo "PASS M the same checks pass with mssql-python"; else echo "FAIL M mssql-python (informational)"; fi
exit $status
