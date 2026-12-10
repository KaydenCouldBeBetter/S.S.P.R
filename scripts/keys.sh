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
# would leave an existing folder's mode as it was.) umask 077 keeps a new folder private from the start.
private_dir() {
  (umask 077 && mkdir -p "$1")
  [ -O "$1" ] || { echo "$1 is not owned by $(id -un)" >&2; exit 1; }
  chmod 700 "$1"
}

# private_file <file>: check it is ours and make it 0600.
private_file() {
  [ -O "$1" ] || { echo "$1 is not owned by $(id -un)" >&2; exit 1; }
  chmod 600 "$1"
}

# inside_tmp <prefix>: a new folder in the container, for this run only.
inside_tmp() {
  podman exec "$CONTAINER" mkdir -p "$INSIDE" && podman exec "$CONTAINER" mktemp -d "$INSIDE/$1.XXXXXX"
}

# remove_inside <folder>: delete a folder made by inside_tmp, and nothing else. Says so if it can't.
remove_inside() {
  [[ "$1" == "$INSIDE"/* && "${1#"$INSIDE"/}" =~ ^[a-z]+\.[A-Za-z0-9]{6}$ ]] ||
    { echo "Refusing to remove '$1' in $CONTAINER" >&2; return 1; }
  podman exec "$CONTAINER" rm -rf -- "$1" ||
    { echo "Could not remove $1 in $CONTAINER. Remove it by hand." >&2; return 1; }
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
  local cert="$1" password="$2" dir="$3" name inside file out cleanup=0
  [ -s "$dir/$cert.cer" ] && [ -s "$dir/$cert.pvk" ] && [ -n "${!password:-}" ] || return 1
  sql_escape "$password"
  name="keycheck_$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
  # Callers test this function's status, which turns set -e off inside it: every step is checked here.
  inside=$(inside_tmp keycheck) || { echo "Could not make a folder in $CONTAINER" >&2; exit 1; }
  for file in "$cert.cer" "$cert.pvk"; do
    podman cp "$dir/$file" "$CONTAINER:$inside/$file" && podman exec -u 0 "$CONTAINER" chown mssql "$inside/$file" ||
      { remove_inside "$inside"; echo "Could not copy $file into $CONTAINER" >&2; exit 1; }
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
  sql sa MSSQL_SA_PASSWORD -d tempdb -Q "IF CERT_ID(N'$name') IS NOT NULL DROP CERTIFICATE $name;" >/dev/null || cleanup=1
  unset DB_KEYCHECK_PASSWORD
  remove_inside "$inside" || cleanup=1
  [ "$cleanup" = 0 ] ||
    { echo "Cleanup after the key check failed: drop certificate $name in tempdb and remove $inside by hand." >&2; exit 1; }
  [ "$out" = "pair ok" ] && return 0
  printf '%s\n' "$out" | grep -E '^(Msg|The |Cannot|pair)' >&2 || true
  return 1
}

# is_published <name> <staged file>: the name is a regular file, not a link, and is the staged file.
is_published() { [ -f "$1" ] && [ ! -L "$1" ] && [ "$1" -ef "$2" ]; }

# export_certificate <certificate> <password variable>: copy it and its private key out to KEY_DIR, once.
# Never overwrites: if KEY_DIR holds a different certificate of that name, or half of a pair, older
# backups may need it. A new pair goes to a staging folder first and is published only when complete.
# Sets EXPORTED_NOW when it wrote a new pair, and CERT_THUMBPRINT to the thumbprint of the pair it checked.
# An existing pair is copied once into a private snapshot; the thumbprint and the check both come from
# that snapshot, so later changes to the live files can't change what was checked.
export_certificate() {
  local cert="$1" password="$2" cer="$KEYS/$1.cer" pvk="$KEYS/$1.pvk" stage inside file snap thumbprint
  EXPORTED_NOW="" CERT_THUMBPRINT=""
  private_dir "$KEYS"
  if [ -e "$cer" ] || [ -e "$pvk" ] || [ -L "$cer" ] || [ -L "$pvk" ]; then
    for file in "$cer" "$pvk"; do
      [ -f "$file" ] && [ ! -L "$file" ] && [ -s "$file" ] ||
        { echo "$KEYS holds only part of $cert, or $file is not a regular file. Nothing was changed." >&2; exit 1; }
    done
    for file in "$cer" "$pvk"; do private_file "$file"; done
    snap=$(mktemp -d "$KEYS/.check.XXXXXX")
    cp "$cer" "$snap/$cert.cer" && cp "$pvk" "$snap/$cert.pvk" && chmod 600 "$snap/$cert.cer" "$snap/$cert.pvk" ||
      { rm -rf "$snap"; echo "Could not copy $cert from $KEYS" >&2; exit 1; }
    thumbprint=$(file_thumbprint "$snap/$cert.cer")
    [ "$thumbprint" = "$(server_thumbprint "$cert")" ] ||
      { rm -rf "$snap"; echo "$cer is a different certificate from the server's. Move it aside first." >&2; exit 1; }
    check_key_pair "$cert" "$password" "$snap" ||
      { rm -rf "$snap"; echo "$pvk is damaged or doesn't open with $password from .env. Move both files aside to export a new pair." >&2; exit 1; }
    rm -rf "$snap"
    CERT_THUMBPRINT=$thumbprint
    echo "$cert already exported to $KEYS and checked"
    return
  fi
  stage=$(mktemp -d "$KEYS/.export.XXXXXX")
  sql_escape "$password"
  inside=$(inside_tmp export)
  if ! { query "BACKUP CERTIFICATE $cert TO FILE = N'$inside/$cert.cer'
                  WITH PRIVATE KEY (FILE = N'$inside/$cert.pvk', ENCRYPTION BY PASSWORD = N'\$(${password}_SQL)');" &&
         podman cp "$CONTAINER:$inside/$cert.cer" "$stage/$cert.cer" &&
         podman cp "$CONTAINER:$inside/$cert.pvk" "$stage/$cert.pvk"; }; then
    remove_inside "$inside"; rm -rf "$stage"
    echo "Export of $cert failed. Nothing was published." >&2; exit 1
  fi
  chmod 600 "$stage/$cert.cer" "$stage/$cert.pvk"
  remove_inside "$inside" || { rm -rf "$stage"; exit 1; }
  thumbprint=$(file_thumbprint "$stage/$cert.cer")
  if ! { [ "$thumbprint" = "$(server_thumbprint "$cert")" ] &&
          check_key_pair "$cert" "$password" "$stage"; }; then
    rm -rf "$stage"
    echo "Export of $cert failed. Nothing was published." >&2; exit 1
  fi
  # Publish without replacing or nesting anything: both names must still be free, ln refuses an existing
  # name, and afterwards both names must be regular files that are the staged files themselves. ln would
  # put a link inside a name that became a folder, so anything else is undone.
  [ -z "${KEYS_TEST_HOOK:-}" ] || "$KEYS_TEST_HOOK" before-publish  # scripts/check_tde_keys.sh only
  if [ ! -e "$pvk" ] && [ ! -L "$pvk" ] && [ ! -e "$cer" ] && [ ! -L "$cer" ] &&
     ln "$stage/$cert.pvk" "$pvk" && ln "$stage/$cert.cer" "$cer" &&
     is_published "$pvk" "$stage/$cert.pvk" && is_published "$cer" "$stage/$cert.cer"; then
    rm -rf "$stage"
  else
    for file in "$pvk" "$pvk/$cert.pvk" "$cer" "$cer/$cert.cer"; do
      if [ -f "$file" ] && [ ! -L "$file" ] && { [ "$file" -ef "$stage/$cert.pvk" ] || [ "$file" -ef "$stage/$cert.cer" ]; }; then
        rm -f "$file"
      fi
    done
    rm -rf "$stage"
    echo "$KEYS changed during the export of $cert. Nothing was published." >&2; exit 1
  fi
  EXPORTED_NOW=1 CERT_THUMBPRINT=$thumbprint
  echo "$cert exported to $KEYS. Keep a copy of it and of .env somewhere else."
}

# import_certificate <certificate> <password variable>: load an exported certificate into a new server.
import_certificate() {
  local cert="$1" password="$2" file inside
  [ -f "$KEYS/$cert.cer" ] && [ -f "$KEYS/$cert.pvk" ] || { echo "$cert files missing from $KEYS" >&2; exit 1; }
  [ -n "${!password:-}" ] || { echo "$password missing from .env; it must be the one used at export" >&2; exit 1; }
  private_dir "$KEYS"
  for file in "$cert.cer" "$cert.pvk"; do private_file "$KEYS/$file"; done
  ensure_master_key
  sql_escape "$password"
  inside=$(inside_tmp import)
  for file in "$cert.cer" "$cert.pvk"; do
    podman cp "$KEYS/$file" "$CONTAINER:$inside/$file" && podman exec -u 0 "$CONTAINER" chown mssql "$inside/$file" ||
      { remove_inside "$inside"; echo "Could not copy $file into $CONTAINER" >&2; exit 1; }
  done
  if ! query "CREATE CERTIFICATE $cert FROM FILE = N'$inside/$cert.cer'
                WITH PRIVATE KEY (FILE = N'$inside/$cert.pvk', DECRYPTION BY PASSWORD = N'\$(${password}_SQL)');"; then
    remove_inside "$inside"
    echo "Import of $cert failed. The copies in $CONTAINER were removed." >&2; exit 1
  fi
  remove_inside "$inside"
  echo "Imported $cert"
}
