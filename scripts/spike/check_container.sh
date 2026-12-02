#!/usr/bin/env bash
# Check A1 (restarts, data kept), A2 (clean stops), B (encrypted sqlcmd connection).
set -euo pipefail
. "$(dirname "$0")/../lib.sh"
CYCLES="${1:-20}"
NAME=db-lab-2-sql
"$ROOT/scripts/start_sql.sh" >/dev/null

enc=$(sql sa MSSQL_SA_PASSWORD -h -1 -W -Q "SET NOCOUNT ON; SELECT encrypt_option FROM sys.dm_exec_connections WHERE session_id = @@SPID")
[ "$enc" = "TRUE" ] && echo "PASS B sqlcmd with ODBC Driver 18 connects; session is encrypted" \
                    || echo "FAIL B encrypt_option=$enc"

marker="m$(date +%s)"
sql sa MSSQL_SA_PASSWORD -Q "IF DB_ID('db_persist') IS NULL CREATE DATABASE db_persist" >/dev/null
sql sa MSSQL_SA_PASSWORD -d db_persist -Q "IF OBJECT_ID('dbo.Marker') IS NULL CREATE TABLE dbo.Marker(v varchar(40)); INSERT dbo.Marker VALUES('$marker')" >/dev/null

failed=0; slowest=0; killed=0; unclean=0
for i in $(seq 1 "$CYCLES"); do
  t0=$(date +%s)
  since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  podman stop -t 60 "$NAME" >/dev/null
  d=$(( $(date +%s) - t0 )); [ "$d" -gt "$slowest" ] && slowest=$d
  code=$(podman inspect "$NAME" --format '{{.State.ExitCode}}')
  [ "$code" = "137" ] && killed=$((killed+1))
  msg=$(podman logs --since "$since" "$NAME" 2>&1 | grep -c 'SQL Trace was stopped due to server shutdown' || true)
  if [ "$code" != 0 ] || [ "$msg" = 0 ]; then unclean=$((unclean+1)); fi
  podman start "$NAME" >/dev/null
  if wait_for_sql; then echo "  cycle $i ok (stop ${d}s, exit $code, shutdown_logged $msg)"; else failed=$((failed+1)); echo "  cycle $i FAILED"; fi
done
crashes=$(podman logs "$NAME" 2>&1 | grep -c 'Reason: 0x0000000' || true)
found=$(sql sa MSSQL_SA_PASSWORD -d db_persist -h -1 -W -Q "SET NOCOUNT ON; SELECT COUNT(*) FROM dbo.Marker WHERE v='$marker'")
echo "cycles=$CYCLES failed=$failed crash_signatures=$crashes slowest_stop=${slowest}s force_killed=$killed unclean_stops=$unclean marker_rows=$found"
if [ "$failed" = 0 ] && [ "$killed" = 0 ] && [ "$found" = 1 ]; then
  echo "PASS A1 container restarts every time and keeps its data"
else
  echo "FAIL A1 see the summary line above"
fi
if [ "$unclean" = 0 ]; then
  echo "PASS A2 every stop exited 0 and logged a normal shutdown"
else
  echo "WARN A2 $unclean of $CYCLES stops did not end normally"
fi
