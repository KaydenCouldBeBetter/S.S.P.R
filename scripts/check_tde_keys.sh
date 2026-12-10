#!/usr/bin/env bash
# Checks that TDE and backup key handling refuses anything that would leave an encrypted database
# unrecoverable. Runs on its own throwaway server (db-lab-2-keytest, no named volume, port 1435) with
# temporary key and backup folders, then removes them. The compose container is left alone.
#
#   ./scripts/check_tde_keys.sh
#
# Cases: a new export stops before encrypting; a truncated private key, a key exported with another
# password, and half a pair are refused without changing any file; reused files are made private;
# an existing AES-128 key, or one under another certificate, is refused; a backup chain from before TDE
# restores on a new server even with a stray TDE file; a TDE chain needs the whole pair; a refused
# restore leaves no copies in the container.
set -uo pipefail
. "$(dirname "$0")/lib.sh"

NAME=db-lab-2-keytest
export CONTAINER=$NAME DB_HOST=127.0.0.1 DB_PORT="${KEYTEST_PORT:-1435}"
IMAGE=$(awk '$1 == "image:" { print $2; exit }' "$ROOT/compose.yaml")
WORK=$(mktemp -d)
LOG="$WORK/step.log"
failures=0

remove() { podman rm --force --volumes --ignore "$NAME" >/dev/null 2>&1; }
trap 'remove; rm -rf "$WORK"' EXIT

start_server() {
  remove
  export MSSQL_SA_PASSWORD
  podman run --detach --name "$NAME" -e ACCEPT_EULA=Y -e MSSQL_SA_PASSWORD -e MSSQL_MEMORY_LIMIT_MB=1536 \
    -p "127.0.0.1:$DB_PORT:1433" -v "$ROOT/database/server/mssql.conf:/var/opt/mssql/mssql.conf:ro,z" \
    --entrypoint /opt/mssql/bin/sqlservr "$IMAGE" >/dev/null
  wait_for_sql
}

q() { sql sa MSSQL_SA_PASSWORD -d master -h -1 -W -Q "SET NOCOUNT ON; $1"; }
report() { # <0 if passed> <text>
  if [ "$1" = 0 ]; then echo "PASS tde-keys $2"; return; fi
  echo "FAIL tde-keys $2"; failures=$((failures + 1))
  tail -5 "$LOG" | sed 's/^/    /'  # the last step's output
}
is_encrypted() { q "SELECT is_encrypted FROM sys.databases WHERE name = N'$1'"; }
dek() { q "SELECT ISNULL((SELECT key_algorithm + CONVERT(varchar(10), key_length) FROM sys.dm_database_encryption_keys
                          WHERE database_id = DB_ID(N'$1')), 'none')"; }
mode() { python3 -c 'import os, stat, sys; print(oct(stat.S_IMODE(os.stat(sys.argv[1]).st_mode))[2:])' "$1"; }
digest() { python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$1"; }
tde() { KEY_DIR="$1" "$ROOT/scripts/enable_tde.sh" "$2" >"$LOG" 2>&1; }
drill() { KEY_DIR="$1" BACKUP_DIR="$2" DB_NAME="$3" "$ROOT/scripts/restore_drill.sh" "${@:4}" >"$LOG" 2>&1; }
TDE_CER=db_lab2_tde_cert.cer TDE_PVK=db_lab2_tde_cert.pvk

echo "== Server 1"
start_server || exit 1
for db in kt1 kt2 kt3 kt4 kt5 kt6; do q "CREATE DATABASE db_lab2_$db;"; done
GOOD="$WORK/keys_good"
drill "$GOOD" "$WORK/b_unused" db_lab2_kt1 keys

tde "$GOOD" db_lab2_kt1; rc=$?
[ $rc = 0 ] && [ -s "$GOOD/$TDE_PVK" ] && [ "$(is_encrypted db_lab2_kt1)" = 0 ]
report $? "a run that exports a new TDE pair stops before encrypting"
tde "$GOOD" db_lab2_kt1; rc=$?
[ $rc = 0 ] && [ "$(is_encrypted db_lab2_kt1)" = 1 ] && [ "$(dek db_lab2_kt1)" = AES256 ]
report $? "the next run checks the pair and encrypts with AES-256"

refused_unchanged() { # <key folder> <label>: TDE on kt2 is refused and no file in the folder changes
  local before after rc
  before=$(cd "$1" && for f in *; do printf '%s %s\n' "$f" "$(digest "$f")"; done)
  tde "$1" db_lab2_kt2; rc=$?
  after=$(cd "$1" && for f in *; do printf '%s %s\n' "$f" "$(digest "$f")"; done)
  [ $rc != 0 ] && [ "$before" = "$after" ] && [ "$(dek db_lab2_kt2)" = none ] && [ "$(is_encrypted db_lab2_kt2)" = 0 ]
  report $? "$2 is refused and nothing changes"
}

dir="$WORK/keys_truncated"; mkdir -m 700 "$dir"; cp "$GOOD/$TDE_CER" "$dir/"
head -c 900 "$GOOD/$TDE_PVK" >"$dir/$TDE_PVK"
refused_unchanged "$dir" "a truncated private key"

dir="$WORK/keys_otherpassword"; mkdir -m 700 "$dir"
DB_KEYTEST_OTHER_PASSWORD="Aa1_$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
export DB_KEYTEST_OTHER_PASSWORD
podman exec "$NAME" mkdir -p /var/opt/mssql/backup/keytest
q "BACKUP CERTIFICATE db_lab2_tde_cert TO FILE = N'/var/opt/mssql/backup/keytest/$TDE_CER'
     WITH PRIVATE KEY (FILE = N'/var/opt/mssql/backup/keytest/$TDE_PVK',
                       ENCRYPTION BY PASSWORD = N'\$(DB_KEYTEST_OTHER_PASSWORD)');"
for f in "$TDE_CER" "$TDE_PVK"; do podman cp "$NAME:/var/opt/mssql/backup/keytest/$f" "$dir/$f"; done
refused_unchanged "$dir" "a pair exported with a password that isn't the one in .env"

dir="$WORK/keys_half_cer"; mkdir -m 700 "$dir"; cp "$GOOD/db_lab2_backup_cert.cer" "$dir/$TDE_CER"
refused_unchanged "$dir" "a lone .cer of another certificate"
dir="$WORK/keys_half_pvk"; mkdir -m 700 "$dir"; cp "$GOOD/$TDE_PVK" "$dir/"
refused_unchanged "$dir" "a lone .pvk"

dir="$WORK/keys_loose"; mkdir "$dir"; cp "$GOOD/$TDE_CER" "$GOOD/$TDE_PVK" "$dir/"
chmod 755 "$dir"; chmod 644 "$dir/$TDE_CER" "$dir/$TDE_PVK"
tde "$dir" db_lab2_kt3; rc=$?
[ $rc = 0 ] && [ "$(mode "$dir")" = 700 ] && [ "$(mode "$dir/$TDE_PVK")" = 600 ] && [ "$(mode "$dir/$TDE_CER")" = 600 ]
report $? "reused key files are made private (folder 700, files 600)"

q "USE db_lab2_kt4; CREATE DATABASE ENCRYPTION KEY WITH ALGORITHM = AES_128
     ENCRYPTION BY SERVER CERTIFICATE db_lab2_tde_cert;" >/dev/null 2>&1
tde "$GOOD" db_lab2_kt4; rc=$?
[ $rc != 0 ] && [ "$(dek db_lab2_kt4)" = AES128 ] && [ "$(is_encrypted db_lab2_kt4)" = 0 ]
report $? "an existing AES-128 database key is refused"
q "CREATE CERTIFICATE db_lab2_keytest_other WITH SUBJECT = N'other';
   USE db_lab2_kt5; CREATE DATABASE ENCRYPTION KEY WITH ALGORITHM = AES_256
     ENCRYPTION BY SERVER CERTIFICATE db_lab2_keytest_other;" >/dev/null 2>&1
tde "$GOOD" db_lab2_kt5; rc=$?
[ $rc != 0 ] && [ "$(is_encrypted db_lab2_kt5)" = 0 ]
report $? "an existing key under another certificate is refused"

# Backup chains: kt6 without TDE, kt1 with TDE. Each needs a log backup after its restore point.
chain() { # <database> <backup folder>: prints the restore point
  local at
  drill "$GOOD" "$2" "$1" full || { cat "$LOG" >&2; return 1; }
  sleep 2; at=$(DB_NAME="$1" "$ROOT/scripts/restore_drill.sh" now); sleep 2
  drill "$GOOD" "$2" "$1" log || { cat "$LOG" >&2; return 1; }
  echo "$at"
}
T6=$(chain db_lab2_kt6 "$WORK/b6") && T1=$(chain db_lab2_kt1 "$WORK/b1") || { echo "FAIL tde-keys backups"; exit 1; }
STRAY="$WORK/keys_stray"; mkdir -m 700 "$STRAY"
cp "$GOOD/db_lab2_backup_cert.cer" "$GOOD/db_lab2_backup_cert.pvk" "$GOOD/$TDE_CER" "$STRAY/"

echo "== Server 2 (empty)"
start_server || exit 1
TARGET=db_lab2_kt6 drill "$STRAY" "$WORK/b6" db_lab2_kt6 restore "$T6"; rc=$?
[ $rc = 0 ] && [ "$(is_encrypted db_lab2_kt6)" = 0 ] &&
  [ "$(q "SELECT COUNT(*) FROM sys.certificates WHERE name = N'db_lab2_tde_cert'")" = 0 ]
report $? "a chain from before TDE restores despite a stray TDE .cer, without loading it"
TARGET=db_lab2_kt1 drill "$STRAY" "$WORK/b1" db_lab2_kt1 restore "$T1"; rc=$?
[ $rc != 0 ] && grep -q "db_lab2_tde_cert files missing" "$LOG" &&
  [ "$(q "SELECT COUNT(*) FROM sys.databases WHERE name = N'db_lab2_kt1'")" = 0 ]
report $? "a TDE chain without the TDE private key is refused before RESTORE starts"
[ -z "$(podman exec "$NAME" ls /var/opt/mssql/backup/from_copy 2>/dev/null)" ]
report $? "a refused restore leaves no backup copies in the container"
TARGET=db_lab2_kt1 drill "$GOOD" "$WORK/b1" db_lab2_kt1 restore "$T1"; rc=$?
[ $rc = 0 ] && [ "$(is_encrypted db_lab2_kt1)" = 1 ]
report $? "the same TDE chain restores with the whole pair and stays encrypted"

if [ "$failures" = 0 ]; then echo "TDE keys: all passed"; else echo "TDE keys: $failures failed"; exit 1; fi
