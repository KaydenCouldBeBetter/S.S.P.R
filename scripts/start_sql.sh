#!/usr/bin/env bash
# Start the local SQL Server container and wait until it accepts sign-ins.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
cd "$ROOT"
podman compose up -d
wait_for_sql
echo "SQL Server is ready on 127.0.0.1:1433"
