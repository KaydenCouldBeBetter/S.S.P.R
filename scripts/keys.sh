# Server certificates in master: backup encryption (US-28) and TDE (NFR-08). Source after lib.sh; don't run it.
#
# Each certificate is protected by master's database master key and exported, with its private key, to
# KEY_DIR. The passwords are in .env and reach sqlcmd as scripting variables, so they stay out of the
# process list. Inside N'...' each one is used as <NAME>_SQL, a copy with every ' doubled (sql_escape).
# A new server needs the exported files and the same .env to read backups or encrypted data.
CONTAINER="${CONTAINER:-db-lab-2-sql}"
[[ "$CONTAINER" == db-lab-2-* ]] || { echo "Only db-lab-2-* containers" >&2; exit 1; }
INSIDE=/var/opt/mssql/backup
KEYS="${KEY_DIR:-$HOME/db-lab-2-keys}"
BACKUP_CERT=db_lab2_backup_cert
TDE_CERT=db_lab2_tde_cert

query() { sql sa MSSQL_SA_PASSWORD -d master -h -1 -W -Q "SET NOCOUNT ON; $1"; }
has_certificate() { [ "$(query "SELECT COUNT(*) FROM sys.certificates WHERE name = N'$1'")" = "1" ]; }
# SHA-1 of the certificate, as sys.certificates.thumbprint shows it.
server_thumbprint() { query "SELECT CONVERT(varchar(42), thumbprint, 1) FROM sys.certificates WHERE name = N'$1'"; }
file_thumbprint() {
  python3 -c 'import hashlib, sys; print("0x" + hashlib.sha1(open(sys.argv[1], "rb").read()).hexdigest().upper())' "$1"
}

# Adds any missing password to .env. Only for passwords that protect something new.
ensure_passwords() {
  local name
  for name in "$@"; do
    if [ -z "${!name:-}" ]; then
      printf '%s=Aa1_%s\n' "$name" "$(python3 -c 'import secrets; print(secrets.token_hex(24))')" >>"$ENV_FILE"
      echo "Added $name to .env"
    fi
  done
  set -a; . "$ENV_FILE"; set +a
}

# sql_escape <variable>...: export <variable>_SQL, the value with each ' doubled, for N'$(<variable>_SQL)'.
sql_escape() {
  local name quote="'"
  for name in "$@"; do export "${name}_SQL=${!name//$quote/$quote$quote}"; done
}

# private_dir <folder>: create it, or check an existing one is ours, and make it 0700. ("mkdir -p -m 700"
# would leave an existing folder's mode as it was.)
private_dir() {
  mkdir -p "$1"
  [ -O "$1" ] || { echo "$1 is not owned by $(id -un)" >&2; exit 1; }
  chmod 700 "$1"
}

# private_file <file>: check it is ours and make it 0600.
private_file() {
  [ -O "$1" ] || { echo "$1 is not owned by $(id -un)" >&2; exit 1; }
  chmod 600 "$1"
}

ensure_master_key() {
  ensure_passwords DB_BACKUP_MASTERKEY_PASSWORD
  sql_escape DB_BACKUP_MASTERKEY_PASSWORD
  query "IF NOT EXISTS (SELECT 1 FROM sys.symmetric_keys WHERE name = N'##MS_DatabaseMasterKey##')
           CREATE MASTER KEY ENCRYPTION BY PASSWORD = N'\$(DB_BACKUP_MASTERKEY_PASSWORD_SQL)';"
}

# check_key_pair <certificate> <password variable> <folder>: prove the pair in <folder> is whole and opens
# with the password in .env. It loads the pair into tempdb under a throwaway name, signs and verifies a
# value with the private key, and drops it again. Matching .cer files alone prove nothing about the .pvk.
check_key_pair() {
  local cert="$1" password="$2" dir="$3" name="keycheck_$$" inside="$INSIDE/keycheck_$$" file out
  [ -s "$dir/$cert.cer" ] && [ -s "$dir/$cert.pvk" ] && [ -n "${!password:-}" ] || return 1
  sql_escape "$password"
  podman exec "$CONTAINER" mkdir -p "$inside"
  for file in "$cert.cer" "$cert.pvk"; do
    podman cp "$dir/$file" "$CONTAINER:$inside/$file"
    podman exec -u 0 "$CONTAINER" chown mssql "$inside/$file"
  done
  # tempdb has no master key, so a throwaway password protects the private key while it is loaded.
  DB_KEYCHECK_PASSWORD="Aa1_$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
  export DB_KEYCHECK_PASSWORD
  out=$(sql sa MSSQL_SA_PASSWORD -d tempdb -h -1 -W -Q "SET NOCOUNT ON;
    CREATE CERTIFICATE $name FROM FILE = N'$inside/$cert.cer'
      WITH PRIVATE KEY (FILE = N'$inside/$cert.pvk', DECRYPTION BY PASSWORD = N'\$(${password}_SQL)',
                        ENCRYPTION BY PASSWORD = N'\$(DB_KEYCHECK_PASSWORD)');
    SELECT CASE WHEN VERIFYSIGNEDBYCERT(CERT_ID(N'$name'), N'db-lab-2',
                       SIGNBYCERT(CERT_ID(N'$name'), N'db-lab-2', N'\$(DB_KEYCHECK_PASSWORD)')) = 1
                THEN 'pair ok' ELSE 'pair broken' END;") || true
  sql sa MSSQL_SA_PASSWORD -d tempdb -Q "IF CERT_ID(N'$name') IS NOT NULL DROP CERTIFICATE $name;" >/dev/null
  unset DB_KEYCHECK_PASSWORD
  podman exec "$CONTAINER" rm -r "$inside"
  [ "$out" = "pair ok" ] && return 0
  printf '%s\n' "$out" | grep -E '^(Msg|The |Cannot|pair)' >&2 || true
  return 1
}

# export_certificate <certificate> <password variable>: copy it and its private key out to KEY_DIR, once.
# Never overwrites: if KEY_DIR holds a different certificate of that name, or half of a pair, older
# backups may need it. A new pair goes to a staging folder first and is published only when complete.
# Sets EXPORTED_NOW when it wrote a new pair.
export_certificate() {
  local cert="$1" password="$2" cer="$KEYS/$1.cer" pvk="$KEYS/$1.pvk" stage inside file
  EXPORTED_NOW=""
  private_dir "$KEYS"
  if [ -e "$cer" ] || [ -e "$pvk" ]; then
    [ -s "$cer" ] && [ -s "$pvk" ] ||
      { echo "$KEYS holds only part of $cert. Find the other file, or move this one aside. Nothing was changed." >&2; exit 1; }
    [ "$(file_thumbprint "$cer")" = "$(server_thumbprint "$cert")" ] ||
      { echo "$cer is a different certificate from the server's. Move it aside first." >&2; exit 1; }
    for file in "$cer" "$pvk"; do private_file "$file"; done
    check_key_pair "$cert" "$password" "$KEYS" ||
      { echo "$pvk is damaged or doesn't open with $password from .env. Move both files aside to export a new pair." >&2; exit 1; }
    echo "$cert already exported to $KEYS and checked"
    return
  fi
  stage=$(mktemp -d "$KEYS/.export.XXXXXX")
  sql_escape "$password"
  inside="$INSIDE/keys_$$"
  podman exec "$CONTAINER" mkdir -p "$inside"
  query "BACKUP CERTIFICATE $cert TO FILE = N'$inside/$cert.cer'
           WITH PRIVATE KEY (FILE = N'$inside/$cert.pvk', ENCRYPTION BY PASSWORD = N'\$(${password}_SQL)');"
  for file in "$cert.cer" "$cert.pvk"; do
    podman cp "$CONTAINER:$inside/$file" "$stage/$file"
    chmod 600 "$stage/$file"
  done
  podman exec "$CONTAINER" rm -r "$inside"
  if ! { [ "$(file_thumbprint "$stage/$cert.cer")" = "$(server_thumbprint "$cert")" ] &&
          check_key_pair "$cert" "$password" "$stage"; }; then
    rm -rf "$stage"
    echo "Export of $cert failed. Nothing was published." >&2; exit 1
  fi
  # ln refuses an existing name, so a file that appeared in the meantime is never replaced.
  if ln "$stage/$cert.pvk" "$pvk" && ln "$stage/$cert.cer" "$cer"; then
    rm -rf "$stage"
  else
    [ "$pvk" -ef "$stage/$cert.pvk" ] && rm "$pvk"
    rm -rf "$stage"
    echo "$KEYS changed during the export of $cert. Nothing was published." >&2; exit 1
  fi
  EXPORTED_NOW=1
  echo "$cert exported to $KEYS. Keep a copy of it and of .env somewhere else."
}

# import_certificate <certificate> <password variable>: load an exported certificate into a new server.
import_certificate() {
  local cert="$1" password="$2" file
  [ -f "$KEYS/$cert.cer" ] && [ -f "$KEYS/$cert.pvk" ] || { echo "$cert files missing from $KEYS" >&2; exit 1; }
  [ -n "${!password:-}" ] || { echo "$password missing from .env; it must be the one used at export" >&2; exit 1; }
  ensure_master_key
  sql_escape "$password"
  podman exec "$CONTAINER" mkdir -p "$INSIDE/keys"
  for file in "$cert.cer" "$cert.pvk"; do
    podman cp "$KEYS/$file" "$CONTAINER:$INSIDE/keys/$file"
    podman exec -u 0 "$CONTAINER" chown mssql "$INSIDE/keys/$file"
  done
  query "CREATE CERTIFICATE $cert FROM FILE = N'$INSIDE/keys/$cert.cer'
           WITH PRIVATE KEY (FILE = N'$INSIDE/keys/$cert.pvk', DECRYPTION BY PASSWORD = N'\$(${password}_SQL)');"
  podman exec "$CONTAINER" rm "$INSIDE/keys/$cert.cer" "$INSIDE/keys/$cert.pvk"
  echo "Imported $cert"
}
