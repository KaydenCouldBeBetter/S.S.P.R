#!/usr/bin/env bash
# Transparent data encryption for one lab database (NFR-08). Local container only. Safe to run again.
#
#   ./scripts/enable_tde.sh                 encrypt db_lab2
#   ./scripts/enable_tde.sh db_lab2_test    encrypt another lab database
#
# Creates db_lab2_tde_cert in master and exports it with its private key to KEY_DIR. A run that exports
# a new pair stops there: copy KEY_DIR and .env off this computer, then run it again. Later runs check
# that the exported pair opens with the password in .env, then give the database an encryption key and
# turn encryption on. Without those files and DB_TDE_CERT_PASSWORD, neither the database files nor their
# backups open on another server.
# To turn encryption off again, follow the rollback note in docs/security-recovery-plan.md.
set -euo pipefail
. "$(dirname "$0")/lib.sh"
. "$(dirname "$0")/keys.sh"

DB="${1:-db_lab2}"
[[ "$DB" =~ ^db_lab2(_[a-z0-9]+)?$ ]] || { echo "Database name must be db_lab2 or db_lab2_<suffix>" >&2; exit 1; }
[ "$(query "SELECT COUNT(*) FROM sys.databases WHERE name = N'$DB'")" = "1" ] ||
  { echo "$DB does not exist. Build it with scripts/setup_local.sh first." >&2; exit 1; }

ensure_passwords DB_TDE_CERT_PASSWORD
ensure_master_key
sql sa MSSQL_SA_PASSWORD -d master -i "$ROOT/database/04_tde_certificate.sql"
export_certificate "$TDE_CERT" DB_TDE_CERT_PASSWORD
if [ -n "$EXPORTED_NOW" ]; then
  echo "Nothing is encrypted yet. Copy $KEYS and .env off this computer, then run this again."
  exit 0
fi
# Use the thumbprint of the pair that was checked, never a fresh read of the live file.
thumbprint=$CERT_THUMBPRINT
[ -z "${KEYS_TEST_HOOK:-}" ] || "$KEYS_TEST_HOOK" after-key-check  # scripts/check_tde_keys.sh only
sql sa MSSQL_SA_PASSWORD -d "$DB" -v DB_TDE_CERT_THUMBPRINT="$thumbprint" -i "$ROOT/database/05_tde_database.sql"

# Encryption runs in the background; state 3 means every page is encrypted.
state=""
for _ in $(seq 1 300); do
  state=$(query "SELECT encryption_state FROM sys.dm_database_encryption_keys WHERE database_id = DB_ID(N'$DB')")
  [ "$state" = "3" ] && break
  sleep 2
done
[ "$state" = "3" ] || { echo "$DB encryption is not finished (state $state). Run this again to check." >&2; exit 1; }
key=$(query "SELECT key_algorithm + ' ' + CONVERT(varchar(10), key_length) + ' '
                    + CONVERT(varchar(42), encryptor_thumbprint, 1)
             FROM sys.dm_database_encryption_keys WHERE database_id = DB_ID(N'$DB')")
[ "$key" = "AES 256 $thumbprint" ] ||
  { echo "$DB's encryption key is \"$key\", not AES 256 under $TDE_CERT ($thumbprint)." >&2; exit 1; }
query "SELECT d.name, k.encryption_state_desc, k.key_algorithm, k.key_length, c.name AS certificate
       FROM sys.dm_database_encryption_keys AS k
       JOIN sys.databases AS d ON d.database_id = k.database_id
       JOIN sys.certificates AS c ON c.thumbprint = k.encryptor_thumbprint
       WHERE k.database_id = DB_ID(N'$DB');"
echo "$DB is encrypted at rest. Take a new full backup: DB_NAME=$DB ./scripts/restore_drill.sh full"
