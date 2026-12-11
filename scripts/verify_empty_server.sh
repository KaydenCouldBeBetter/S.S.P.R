#!/usr/bin/env bash
# Sprint 1 exit test: build on a completely empty SQL Server, twice.
#
# Each round starts a throwaway container (db-lab-2-verify, no named volume, port 1434), builds
# db_lab2 and the test database on it, builds db_lab2 again to show the scripts re-run, then removes
# the container and its data. The compose container and every other container are left alone.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

NAME=db-lab-2-verify
export DB_HOST=127.0.0.1 DB_PORT=1434
IMAGE=$(awk '$1 == "image:" { print $2; exit }' "$ROOT/compose.yaml")
LOGS=$(mktemp -d)

remove() { podman rm --force --volumes --ignore "$NAME" >/dev/null; }
trap 'remove; rm -rf "$LOGS"' EXIT

run() {  # label, command...
  local label="$1"; shift
  if "$@" >"$LOGS/step.log" 2>&1; then
    echo "OK   $label  $(grep -E '^TESTS:' "$LOGS/step.log" || true)"
  else
    echo "FAILED $label" >&2; grep -E '^FAIL|^Msg|Error' -A2 "$LOGS/step.log" | tail -40 >&2; exit 1
  fi
}

for round in 1 2; do
  echo "== Round $round: new empty server"
  remove
  export MSSQL_SA_PASSWORD
  # "-e NAME" with no value passes the variable through, so the password is not on the command line.
  podman run --detach --name "$NAME" -e ACCEPT_EULA=Y -e MSSQL_SA_PASSWORD -e MSSQL_MEMORY_LIMIT_MB=2560 \
    -p 127.0.0.1:1434:1433 -v "$ROOT/database/server/mssql.conf:/var/opt/mssql/mssql.conf:ro,z" \
    --entrypoint /opt/mssql/bin/sqlservr "$IMAGE" >/dev/null
  wait_for_sql
  run "build db_lab2 on an empty server" "$ROOT/scripts/setup_local.sh" db_lab2
  run "run the same build again"         "$ROOT/scripts/setup_local.sh" db_lab2
  run "build and test db_lab2_test"      "$ROOT/scripts/setup_local.sh" db_lab2_test
done
echo "Exit test passed: two builds from an empty server, with re-runs and all tests."
