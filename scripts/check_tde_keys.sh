#!/usr/bin/env bash
# Checks that TDE and backup key handling refuses anything that would leave an encrypted database
# unrecoverable. Runs on its own throwaway server (db-lab-2-keytest-<pid>, no named volume, port 1435)
# with temporary key and backup folders, then removes them. The compose container is left alone.
#
#   ./scripts/check_tde_keys.sh
#
# The three key passwords are replaced, in a temporary copy of .env, with values containing ' " $ $( \
# and spaces, so every case also exercises the quoting. Cases: a new export stops before encrypting;
# a truncated private key, a key exported with another password, half a pair, and a folder in place of
# a key file are refused without changing anything; a folder that appears just before publishing is
# not nested into; the thumbprint used is the one checked, even if the live file changes afterwards;
# reused files are made private; an existing AES-128 key, or one under another certificate, is refused;
# tracing never prints a password; a backup chain from before TDE restores on a new server despite a
# stray TDE file; a TDE chain needs the whole pair; a restore removes only its own copies.
set -uo pipefail
. "$(dirname "$0")/lib.sh"
umask 077

NAME="db-lab-2-keytest-$$"
export CONTAINER=$NAME DB_HOST=127.0.0.1 DB_PORT="${KEYTEST_PORT:-1435}"
IMAGE=$(awk '$1 == "image:" { print $2; exit }' "$ROOT/compose.yaml")
WORK=$(mktemp -d)
LOG="$WORK/step.log"
INSIDE=/var/opt/mssql/backup
failures=0

remove() { podman rm --force --volumes --ignore "$NAME" >/dev/null 2>&1; }
trap 'remove; rm -rf "$WORK"' EXIT

# A copy of .env with awkward key passwords; the scripts read it through ENV_FILE.
PASSWORDS="DB_BACKUP_MASTERKEY_PASSWORD DB_BACKUP_CERT_PASSWORD DB_TDE_CERT_PASSWORD"
grep -v -E "^(${PASSWORDS// /|})=" "$ENV_FILE" >"$WORK/env"
for name in $PASSWORDS; do
  printf '%s=%q\n' "$name" "Aa1_it's \"q\" \$x \$(y) \\ z ${name%_PASSWORD}" >>"$WORK/env"
done
export ENV_FILE="$WORK/env"
set -a; . "$ENV_FILE"; set +a

# The scripts call this between steps when KEYS_TEST_HOOK names it.
cat >"$WORK/hook.sh" <<'EOF'
#!/usr/bin/env bash
case "$1" in
  after-key-check) [ -z "${HOOK_SWAP_CER:-}" ] || cp "$HOOK_SWAP_CER" "$KEY_DIR/db_lab2_tde_cert.cer" ;;
  before-publish)  [ -z "${HOOK_FOLDER_PVK:-}" ] || mkdir "$KEY_DIR/db_lab2_tde_cert.pvk" ;;
esac
EOF
chmod 700 "$WORK/hook.sh"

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
dek_thumbprint() { q "SELECT CONVERT(varchar(42), encryptor_thumbprint, 1) FROM sys.dm_database_encryption_keys
                      WHERE database_id = DB_ID(N'$1')"; }
cert_thumbprint() { q "SELECT CONVERT(varchar(42), thumbprint, 1) FROM sys.certificates WHERE name = N'$1'"; }
mode() { python3 -c 'import os, stat, sys; print(oct(stat.S_IMODE(os.stat(sys.argv[1]).st_mode))[2:])' "$1"; }
digest() { python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$1"; }
listing() { (cd "$1" && for f in * .[!.]*; do [ -e "$f" ] && printf '%s %s\n' "$f" "$( [ -f "$f" ] && digest "$f" || echo dir)"; done); }
tde() { KEY_DIR="$1" KEYS_TEST_HOOK="$WORK/hook.sh" "$ROOT/scripts/enable_tde.sh" "$2" >"$LOG" 2>&1; }
drill() { KEY_DIR="$1" BACKUP_DIR="$2" DB_NAME="$3" "$ROOT/scripts/restore_drill.sh" "${@:4}" >"$LOG" 2>&1; }
TDE_CER=db_lab2_tde_cert.cer TDE_PVK=db_lab2_tde_cert.pvk

echo "== Server 1"
start_server || exit 1
for db in kt1 kt2 kt3 kt4 kt5 kt6 kt7; do q "CREATE DATABASE db_lab2_$db;"; done
GOOD="$WORK/keys_good"
drill "$GOOD" "$WORK/b_unused" db_lab2_kt1 keys || { cat "$LOG"; echo "FAIL tde-keys backup keys"; exit 1; }

tde "$GOOD" db_lab2_kt1; rc=$?
[ $rc = 0 ] && grep -q "Nothing is encrypted yet" "$LOG" && [ -s "$GOOD/$TDE_PVK" ] && [ "$(is_encrypted db_lab2_kt1)" = 0 ]
report $? "a run that exports a new TDE pair stops before encrypting"
tde "$GOOD" db_lab2_kt1; rc=$?
[ $rc = 0 ] && [ "$(is_encrypted db_lab2_kt1)" = 1 ] && [ "$(dek db_lab2_kt1)" = AES256 ]
report $? "the next run checks the pair and encrypts with AES-256 (passwords with ' \" \$ \$( \\ and spaces)"
TDE_THUMBPRINT=$(cert_thumbprint db_lab2_tde_cert)

refused_unchanged() { # <key folder> <expected message> <label>: TDE on kt2 is refused and nothing changes
  local before after rc
  before=$(listing "$1")
  tde "$1" db_lab2_kt2; rc=$?
  after=$(listing "$1")
  [ $rc != 0 ] && grep -q -- "$2" "$LOG" && [ "$before" = "$after" ] &&
    [ "$(dek db_lab2_kt2)" = none ] && [ "$(is_encrypted db_lab2_kt2)" = 0 ]
  report $? "$3 is refused and nothing changes"
}

dir="$WORK/keys_truncated"; mkdir "$dir"; cp "$GOOD/$TDE_CER" "$dir/"
head -c 900 "$GOOD/$TDE_PVK" >"$dir/$TDE_PVK"
refused_unchanged "$dir" "is damaged or doesn't open" "a truncated private key"

dir="$WORK/keys_otherpassword"; mkdir "$dir"
DB_KEYTEST_OTHER_PASSWORD="Aa1_$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
export DB_KEYTEST_OTHER_PASSWORD
other=$(podman exec "$NAME" mktemp -d "$INSIDE/keytest.XXXXXX")
q "BACKUP CERTIFICATE db_lab2_tde_cert TO FILE = N'$other/$TDE_CER'
     WITH PRIVATE KEY (FILE = N'$other/$TDE_PVK', ENCRYPTION BY PASSWORD = N'\$(DB_KEYTEST_OTHER_PASSWORD)');"
for f in "$TDE_CER" "$TDE_PVK"; do podman cp "$NAME:$other/$f" "$dir/$f"; done
podman exec "$NAME" rm -rf -- "$other"
refused_unchanged "$dir" "is damaged or doesn't open" "a pair exported with a password that isn't the one in .env"

dir="$WORK/keys_half_cer"; mkdir "$dir"; cp "$GOOD/db_lab2_backup_cert.cer" "$dir/$TDE_CER"
refused_unchanged "$dir" "holds only part" "a lone .cer of another certificate"
dir="$WORK/keys_half_pvk"; mkdir "$dir"; cp "$GOOD/$TDE_PVK" "$dir/"
refused_unchanged "$dir" "holds only part" "a lone .pvk"
dir="$WORK/keys_folder_pvk"; mkdir -p "$dir/$TDE_PVK"; cp "$GOOD/$TDE_CER" "$dir/"
refused_unchanged "$dir" "is not a regular file" "a folder in place of the .pvk"

# A folder appears at the .pvk name after the export is checked and before it is published.
dir="$WORK/keys_race"; mkdir "$dir"
HOOK_FOLDER_PVK=1 tde "$dir" db_lab2_kt2; rc=$?
[ $rc != 0 ] && grep -q "changed during the export" "$LOG" && [ -d "$dir/$TDE_PVK" ] &&
  [ -z "$(ls -A "$dir/$TDE_PVK")" ] && [ "$(ls -A "$dir")" = "$TDE_PVK" ] && [ "$(dek db_lab2_kt2)" = none ]
report $? "a folder that appears before publishing is refused, with nothing nested or left behind"

# The live .cer is swapped for another certificate after the check; enablement uses what was checked.
dir="$WORK/keys_swap"; mkdir "$dir"; cp "$GOOD/$TDE_CER" "$GOOD/$TDE_PVK" "$dir/"
HOOK_SWAP_CER="$GOOD/db_lab2_backup_cert.cer" tde "$dir" db_lab2_kt7; rc=$?
[ $rc = 0 ] && [ "$(digest "$dir/$TDE_CER")" = "$(digest "$GOOD/db_lab2_backup_cert.cer")" ] &&
  [ "$(is_encrypted db_lab2_kt7)" = 1 ] && [ "$(dek_thumbprint db_lab2_kt7)" = "$TDE_THUMBPRINT" ]
report $? "a .cer swapped after the check doesn't change the certificate used"

dir="$WORK/keys_loose"; mkdir "$dir"; cp "$GOOD/$TDE_CER" "$GOOD/$TDE_PVK" "$dir/"
chmod 755 "$dir"; chmod 644 "$dir/$TDE_CER" "$dir/$TDE_PVK"
tde "$dir" db_lab2_kt3; rc=$?
[ $rc = 0 ] && [ "$(mode "$dir")" = 700 ] && [ "$(mode "$dir/$TDE_PVK")" = 600 ] && [ "$(mode "$dir/$TDE_CER")" = 600 ]
report $? "reused key files are made private (folder 700, files 600)"

q "USE db_lab2_kt4; CREATE DATABASE ENCRYPTION KEY WITH ALGORITHM = AES_128
     ENCRYPTION BY SERVER CERTIFICATE db_lab2_tde_cert;" >/dev/null 2>&1
tde "$GOOD" db_lab2_kt4; rc=$?
[ $rc != 0 ] && grep -q "Msg 50003" "$LOG" && [ "$(dek db_lab2_kt4)" = AES128 ] && [ "$(is_encrypted db_lab2_kt4)" = 0 ]
report $? "an existing AES-128 database key is refused (Msg 50003)"
q "CREATE CERTIFICATE db_lab2_keytest_other WITH SUBJECT = N'other';
   USE db_lab2_kt5; CREATE DATABASE ENCRYPTION KEY WITH ALGORITHM = AES_256
     ENCRYPTION BY SERVER CERTIFICATE db_lab2_keytest_other;" >/dev/null 2>&1
tde "$GOOD" db_lab2_kt5; rc=$?
[ $rc != 0 ] && grep -q "Msg 50003" "$LOG" && [ "$(is_encrypted db_lab2_kt5)" = 0 ] &&
  [ "$(dek_thumbprint db_lab2_kt5)" = "$(cert_thumbprint db_lab2_keytest_other)" ]
report $? "an existing key under another certificate is refused (Msg 50003)"

KEY_DIR="$GOOD" bash -x "$ROOT/scripts/enable_tde.sh" db_lab2_kt1 >"$LOG" 2>&1; rc=$?
leaked=0 quote="'"
for name in MSSQL_SA_PASSWORD $PASSWORDS; do
  grep -q -F -- "${!name}" "$LOG" && leaked=1
  grep -q -F -- "${!name//$quote/$quote$quote}" "$LOG" && leaked=1
done
[ $rc = 0 ] && grep -q '^+' "$LOG" && [ $leaked = 0 ]
report $? "bash -x on enable_tde.sh prints no password"

# Backup chains: kt6 without TDE, kt1 with TDE. Each needs a log backup after its restore point.
chain() { # <database> <backup folder>: prints the restore point
  local at
  drill "$GOOD" "$2" "$1" full || { cat "$LOG" >&2; return 1; }
  sleep 2; at=$(DB_NAME="$1" "$ROOT/scripts/restore_drill.sh" now); sleep 2
  drill "$GOOD" "$2" "$1" log || { cat "$LOG" >&2; return 1; }
  echo "$at"
}
T6=$(chain db_lab2_kt6 "$WORK/b6") || { echo "FAIL tde-keys backups of kt6"; exit 1; }
T1=$(chain db_lab2_kt1 "$WORK/b1") || { echo "FAIL tde-keys backups of kt1"; exit 1; }
STRAY="$WORK/keys_stray"; mkdir "$STRAY"
cp "$GOOD/db_lab2_backup_cert.cer" "$GOOD/db_lab2_backup_cert.pvk" "$GOOD/$TDE_CER" "$STRAY/"
chmod 755 "$STRAY"; chmod 644 "$STRAY"/*

echo "== Server 2 (empty)"
start_server || exit 1
# Files another restore run would own: one in the old shared folder under this run's file name, one
# in a folder of its own. This run must leave both alone.
full6=$(basename "$(ls "$WORK"/b6/*_full.bak)")
podman exec "$NAME" mkdir -p "$INSIDE/from_copy" "$INSIDE/restore.Other1"
podman exec "$NAME" touch "$INSIDE/from_copy/$full6" "$INSIDE/restore.Other1/$full6"
TARGET=db_lab2_kt6 drill "$STRAY" "$WORK/b6" db_lab2_kt6 restore "$T6"; rc=$?
[ $rc = 0 ] && [ "$(is_encrypted db_lab2_kt6)" = 0 ] && [ "$(cert_thumbprint db_lab2_tde_cert)" = "" ]
report $? "a chain from before TDE restores despite a stray TDE .cer, without loading it"
[ "$(mode "$STRAY")" = 700 ] && [ "$(mode "$STRAY/db_lab2_backup_cert.pvk")" = 600 ]
report $? "the restore makes the key files it imports private"
podman exec "$NAME" test -e "$INSIDE/from_copy/$full6" && podman exec "$NAME" test -e "$INSIDE/restore.Other1/$full6"
report $? "a restore leaves other runs' copies alone"
TARGET=db_lab2_kt1 drill "$STRAY" "$WORK/b1" db_lab2_kt1 restore "$T1"; rc=$?
[ $rc != 0 ] && grep -q "db_lab2_tde_cert files missing" "$LOG" &&
  [ "$(q "SELECT COUNT(*) FROM sys.databases WHERE name = N'db_lab2_kt1'")" = 0 ]
report $? "a TDE chain without the TDE private key is refused before RESTORE starts"
left=$(podman exec "$NAME" ls -A "$INSIDE"); rc=$?
[ $rc = 0 ] && [ -z "$(printf '%s\n' "$left" | grep -E '^(restore|keycheck|import|export)\.' | grep -v -x 'restore.Other1')" ]
report $? "a refused restore leaves no folder of its own in the container (listing worked: rc $rc)"
TARGET=db_lab2_kt1 drill "$GOOD" "$WORK/b1" db_lab2_kt1 restore "$T1"; rc=$?
[ $rc = 0 ] && [ "$(is_encrypted db_lab2_kt1)" = 1 ]
report $? "the same TDE chain restores with the whole pair and stays encrypted"

if [ "$failures" = 0 ]; then echo "TDE keys: all passed"; else echo "TDE keys: $failures failed"; exit 1; fi
