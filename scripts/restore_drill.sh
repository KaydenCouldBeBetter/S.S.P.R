#!/usr/bin/env bash
# Encrypted backups and point-in-time restore (US-28, NFR-08, NFR-13). Local container only.
#
#   ./scripts/restore_drill.sh keys              create the backup certificate and export it (run once)
#   ./scripts/restore_drill.sh full              full backup, then copy it out of the container
#   ./scripts/restore_drill.sh log               transaction log backup, then copy it out
#   ./scripts/restore_drill.sh auto              the day's first run takes a full backup, later runs a log backup
#   ./scripts/restore_drill.sh schedule          run "auto" every 30 minutes with a systemd user timer
#   ./scripts/restore_drill.sh now               print the SQL Server time, to use as a restore point
#   ./scripts/restore_drill.sh restore "<time>"  restore the copies to that time, into a new database
#
# DB_NAME is the source (db_lab2). TARGET is the new database (db_lab2_restore). The restore never
# overwrites a database: it stops if TARGET exists. Backups are AES-256 encrypted. The certificate that
# opens them is exported to KEY_DIR, apart from the backups; its passwords are in .env. Losing the
# certificate files or those passwords makes the backups unreadable on a new server.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

DB="${DB_NAME:-db_lab2}"
TARGET="${TARGET:-db_lab2_restore}"
for name in "$DB" "$TARGET"; do
  [[ "$name" =~ ^db_lab2(_[a-z0-9]+)?$ ]] || { echo "Database name must be db_lab2 or db_lab2_<suffix>" >&2; exit 1; }
done
CONTAINER="${CONTAINER:-db-lab-2-sql}"
[[ "$CONTAINER" == db-lab-2-* ]] || { echo "Only db-lab-2-* containers" >&2; exit 1; }
INSIDE=/var/opt/mssql/backup
OUTSIDE="${BACKUP_DIR:-$HOME/db-lab-2-backups}"
KEYS="${KEY_DIR:-$HOME/db-lab-2-keys}"
CERT=db_lab2_backup_cert

query() { sql sa MSSQL_SA_PASSWORD -d master -h -1 -W -Q "SET NOCOUNT ON; $1"; }
has_certificate() { [ "$(query "SELECT COUNT(*) FROM sys.certificates WHERE name = N'$CERT'")" = "1" ]; }

# Passwords are sqlcmd variables, read from the environment, so they stay out of the process list.
ensure_passwords() {
  local name
  for name in DB_BACKUP_MASTERKEY_PASSWORD DB_BACKUP_CERT_PASSWORD; do
    if [ -z "${!name:-}" ]; then
      printf '%s=Aa1_%s\n' "$name" "$(python3 -c 'import secrets; print(secrets.token_hex(24))')" >>"$ROOT/.env"
      echo "Added $name to .env"
    fi
  done
  set -a; . "$ROOT/.env"; set +a
}

ensure_master_key() {
  query "IF NOT EXISTS (SELECT 1 FROM sys.symmetric_keys WHERE name = N'##MS_DatabaseMasterKey##')
           CREATE MASTER KEY ENCRYPTION BY PASSWORD = N'\$(DB_BACKUP_MASTERKEY_PASSWORD)';"
}

keys() {
  ensure_passwords
  ensure_master_key
  has_certificate || query "CREATE CERTIFICATE $CERT WITH SUBJECT = N'DB Lab 2 backup encryption',
                              EXPIRY_DATE = N'2031-12-31';"
  if [ -f "$KEYS/$CERT.cer" ] && [ -f "$KEYS/$CERT.pvk" ]; then
    echo "Certificate already exported to $KEYS"
    return
  fi
  local inside="$INSIDE/keys_$$"
  podman exec "$CONTAINER" mkdir -p "$inside"
  query "BACKUP CERTIFICATE $CERT TO FILE = N'$inside/$CERT.cer'
           WITH PRIVATE KEY (FILE = N'$inside/$CERT.pvk', ENCRYPTION BY PASSWORD = N'\$(DB_BACKUP_CERT_PASSWORD)');"
  mkdir -p -m 700 "$KEYS"
  for file in "$CERT.cer" "$CERT.pvk"; do
    podman cp "$CONTAINER:$inside/$file" "$KEYS/$file"
    chmod 600 "$KEYS/$file"
    podman exec "$CONTAINER" rm "$inside/$file"
  done
  podman exec "$CONTAINER" rmdir "$inside"
  echo "Certificate exported to $KEYS. Keep a copy of it and of .env somewhere else."
}

# A new server has no certificate: load the exported one before reading any backup.
import_keys() {
  [ -f "$KEYS/$CERT.cer" ] && [ -f "$KEYS/$CERT.pvk" ] || { echo "Certificate files missing from $KEYS" >&2; exit 1; }
  ensure_passwords
  ensure_master_key
  podman exec "$CONTAINER" mkdir -p "$INSIDE/keys"
  for file in "$CERT.cer" "$CERT.pvk"; do
    podman cp "$KEYS/$file" "$CONTAINER:$INSIDE/keys/$file"
    podman exec -u 0 "$CONTAINER" chown mssql "$INSIDE/keys/$file"
  done
  query "CREATE CERTIFICATE $CERT FROM FILE = N'$INSIDE/keys/$CERT.cer'
           WITH PRIVATE KEY (FILE = N'$INSIDE/keys/$CERT.pvk', DECRYPTION BY PASSWORD = N'\$(DB_BACKUP_CERT_PASSWORD)');"
  podman exec "$CONTAINER" rm "$INSIDE/keys/$CERT.cer" "$INSIDE/keys/$CERT.pvk"
}

backup() { # <DATABASE|LOG> <suffix>
  local file="${DB}_$(date -u +%Y%m%dT%H%M%S)_$2"
  has_certificate || { echo "No backup certificate. Run: $0 keys" >&2; exit 1; }
  podman exec "$CONTAINER" mkdir -p "$INSIDE"
  query "BACKUP $1 [$DB] TO DISK = N'$INSIDE/$file'
           WITH CHECKSUM, INIT, ENCRYPTION (ALGORITHM = AES_256, SERVER CERTIFICATE = $CERT);
         RESTORE VERIFYONLY FROM DISK = N'$INSIDE/$file' WITH CHECKSUM;"
  mkdir -p -m 700 "$OUTSIDE"
  podman cp "$CONTAINER:$INSIDE/$file" "$OUTSIDE/$file.part"
  chmod 600 "$OUTSIDE/$file.part"
  mv "$OUTSIDE/$file.part" "$OUTSIDE/$file"
  podman exec "$CONTAINER" rm "$INSIDE/$file"
  echo "Copied to $OUTSIDE/$file"
}

auto() {
  if compgen -G "$OUTSIDE/${DB}_$(date -u +%Y%m%d)T*_full.bak" >/dev/null; then
    backup LOG log.trn
  else
    backup DATABASE full.bak
  fi
}

schedule() {
  has_certificate || { echo "No backup certificate. Run: $0 keys" >&2; exit 1; }
  local units="$HOME/.config/systemd/user"
  mkdir -p "$units"
  cat >"$units/db-lab-2-backup.service" <<EOF
[Unit]
Description=DB Lab 2 encrypted backup

[Service]
Type=oneshot
Environment=DB_NAME=$DB
ExecStart="$ROOT/scripts/restore_drill.sh" auto
EOF
  cat >"$units/db-lab-2-backup.timer" <<EOF
[Unit]
Description=DB Lab 2 backup every 30 minutes

[Timer]
OnCalendar=*:0/30
Persistent=true

[Install]
WantedBy=timers.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable --now db-lab-2-backup.timer
  systemctl --user list-timers db-lab-2-backup.timer --no-pager
}

restore() { # <point in time, from "now">
  local stop="$1" full="" log reached="" started=$SECONDS
  [[ "$stop" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,3})?$ ]] ||
    { echo "Time must look like 2026-12-09T23:59:59 (see: $0 now)" >&2; exit 1; }
  [ "$(query "SELECT COUNT(*) FROM sys.databases WHERE name = N'$TARGET'")" = "0" ] ||
    { echo "$TARGET already exists. Pick another name with TARGET=..." >&2; exit 1; }

  # File names carry their UTC start time. Use the newest full backup started before the restore point,
  # then each log backup up to the first one started after it.
  local stamp="${stop%.*}"
  stamp="${stamp//[-:]/}"
  local file at
  for file in "$OUTSIDE/${DB}"_[0-9]*_full.bak; do
    [ -e "$file" ] || continue
    at="${file#"$OUTSIDE/${DB}_"}"; at="${at%_full.bak}"
    [[ "$at" < "$stamp" ]] && full="$file"
  done
  [ -n "$full" ] || { echo "No full backup of $DB older than $stop in $OUTSIDE" >&2; exit 1; }
  local logs=()
  for log in "$OUTSIDE/${DB}"_[0-9]*_log.trn; do
    [ -e "$log" ] && [[ "$log" > "$full" ]] || continue
    logs+=("$log")
    at="${log#"$OUTSIDE/${DB}_"}"; at="${at%_log.trn}"
    if [[ "$at" > "$stamp" ]]; then reached=yes; break; fi
  done
  [ -n "$reached" ] || { echo "No log backup taken after $stop. Run: $0 log" >&2; exit 1; }

  has_certificate || import_keys
  sql sa MSSQL_SA_PASSWORD -d master -i "$ROOT/database/00_server_local.sql"

  # Restore from the copies outside the container, to show those copies are usable.
  local from="$INSIDE/from_copy"
  podman exec "$CONTAINER" mkdir -p "$from"
  for file in "$full" "${logs[@]}"; do
    podman cp "$file" "$CONTAINER:$from/$(basename "$file")"
    podman exec -u 0 "$CONTAINER" chown mssql "$from/$(basename "$file")"
  done

  local data=/var/opt/mssql/data
  query "RESTORE DATABASE [$TARGET] FROM DISK = N'$from/$(basename "$full")'
         WITH NORECOVERY, CHECKSUM,
              MOVE N'$DB' TO N'$data/$TARGET.mdf', MOVE N'${DB}_log' TO N'$data/${TARGET}_log.ldf';"
  for log in "${logs[@]}"; do
    query "RESTORE LOG [$TARGET] FROM DISK = N'$from/$(basename "$log")' WITH NORECOVERY, STOPAT = N'$stop';"
  done
  query "RESTORE DATABASE [$TARGET] WITH RECOVERY; DBCC CHECKDB ([$TARGET]) WITH NO_INFOMSGS;"
  for file in "$full" "${logs[@]}"; do podman exec "$CONTAINER" rm "$from/$(basename "$file")"; done
  echo "Restored $TARGET to $stop and checked it in $((SECONDS - started)) seconds."
}

# One backup at a time, so a scheduled run and a manual one cannot interleave the log chain.
case "${1:-}" in
  full|log|auto) mkdir -p -m 700 "$OUTSIDE"; exec 9>"$OUTSIDE/.lock"; flock -w 600 9 ;;
esac

case "${1:-}" in
  keys)     keys ;;
  full)     backup DATABASE full.bak ;;
  log)      backup LOG log.trn ;;
  auto)     auto ;;
  schedule) schedule ;;
  now)      query "SELECT CONVERT(varchar(23), GETDATE(), 126)" ;;
  restore)  restore "${2:?give the time, in quotes}" ;;
  *)        sed -n '2,15p' "$0"; exit 1 ;;
esac
