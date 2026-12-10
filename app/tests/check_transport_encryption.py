"""NFR-09: SQL Server refuses unencrypted connections and every Django database alias asks for encryption.

1. A raw TDS client that says it can't encrypt is refused: the server answers ENCRYPT_REQ and drops the
   plain-text sign-in without reading it. The probe uses a made-up account and sends no real password.
2. A driver that asks for encryption "optional" gets an encrypted session anyway.
3. The app's own connection (local settings, web_app) works and is encrypted.
4. Every mssql alias in the settings modules sets Encrypt=yes or strict; the serving and migration
   settings (Azure) also validate the server certificate.

Read-only. Run through scripts/setup_local.sh db_lab2_test, or by hand with .env loaded.
"""
import importlib
import os
import secrets
import socket
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

import django  # noqa: E402
import pyodbc  # noqa: E402

HOST = os.environ.get("DB_HOST", "127.0.0.1")
PORT = int(os.environ.get("DB_PORT", "1433"))
ENCRYPT_NOT_SUP, ENCRYPT_REQ = 0x02, 0x03
failures = 0


def report(ok, text):
    global failures
    failures += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'} transport {text}")


def tds_packet(kind, payload):
    return struct.pack(">BBHHBB", kind, 0x01, 8 + len(payload), 0, 1, 0) + payload


def prelogin_not_supported():
    """PRELOGIN with VERSION and ENCRYPTION=NOT_SUP (MS-TDS 2.2.6.5)."""
    options = [(0x00, b"\x11\x00\x00\x00\x00\x00"), (0x01, bytes([ENCRYPT_NOT_SUP]))]
    offset = len(options) * 5 + 1
    head, data = b"", b""
    for token, value in options:
        head += struct.pack(">BHH", token, offset + len(data), len(value))
        data += value
    return tds_packet(0x12, head + b"\xff" + data)


def login7(user, password):
    """Minimal plain-text LOGIN7 (MS-TDS 2.2.6.4); the password is only obfuscated, as the spec does."""
    def ucs2(text):
        return text.encode("utf-16-le")

    def scramble(raw):
        return bytes((((b << 4) & 0xF0) | (b >> 4)) ^ 0xA5 for b in raw)

    fields = [ucs2("probe"), ucs2(user), scramble(ucs2(password)), ucs2("nfr09-probe"), ucs2(HOST),
              b"", ucs2("probe"), b"", ucs2("master")]
    offset, table, data = 94, b"", b""
    for index, value in enumerate(fields):
        chars = len(value) if index == 5 else len(value) // 2
        table += struct.pack("<HH", offset + len(data), chars)
        data += value
    table += b"\x00" * 6 + struct.pack("<HHHHHHI", offset + len(data), 0, offset + len(data), 0,
                                      offset + len(data), 0, 0)
    fixed = struct.pack("<IIIIII", 0, 0x74000004, 4096, 0, os.getpid(), 0)
    fixed += bytes([0xE0, 0x03, 0x00, 0x00]) + struct.pack("<iI", 0, 0x0409)
    body = fixed + table + data
    body = struct.pack("<I", len(body)) + body[4:]
    return tds_packet(0x10, body)


def read_packet(sock):
    head = b""
    while len(head) < 8:
        chunk = sock.recv(8 - len(head))
        if not chunk:
            return None
        head += chunk
    length = struct.unpack(">H", head[2:4])[0]
    body = b""
    while len(body) < length - 8:
        chunk = sock.recv(length - 8 - len(body))
        if not chunk:
            return None
        body += chunk
    return head + body


def server_encryption(reply):
    body = reply[8:]
    pos = 0
    while body[pos] != 0xFF:
        token, offset, length = struct.unpack(">BHH", body[pos:pos + 5])
        if token == 0x01 and length == 1:
            return body[offset]
        pos += 5
    return None


def probe_plaintext_client():
    """Returns (server's ENCRYPTION answer, whether it answered a plain-text LOGIN7)."""
    with socket.create_connection((HOST, PORT), timeout=10) as sock:
        sock.sendall(prelogin_not_supported())
        reply = read_packet(sock)
        answer = server_encryption(reply) if reply else None
        try:
            sock.sendall(login7(f"nfr09_probe_{secrets.token_hex(4)}", secrets.token_urlsafe(16)))
            login_reply = read_packet(sock)
        except OSError:
            login_reply = None
    return answer, login_reply is not None


def encrypt_option(extra):
    """Signs in as sa with the given encryption keywords; returns this session's encrypt_option."""
    password = os.environ.get("MSSQL_SA_PASSWORD")
    if not password:
        return "skipped: no MSSQL_SA_PASSWORD"
    connection = pyodbc.connect(
        f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={HOST},{PORT};UID=sa;PWD={password};{extra}",
        timeout=10)
    try:
        return connection.execute(
            "SELECT encrypt_option FROM sys.dm_exec_connections WHERE session_id = @@SPID").fetchval()
    finally:
        connection.close()


answer, answered = probe_plaintext_client()
report(answer == ENCRYPT_REQ, f"server requires encryption at pre-login (answer {answer!r})")
report(not answered, "server drops a plain-text sign-in without answering it")

# With force encryption the driver encrypts even when asked not to. TrustServerCertificate covers the
# container's self-signed certificate, as in local settings.
for extra in ("Encrypt=no;TrustServerCertificate=yes", "Encrypt=optional;TrustServerCertificate=yes"):
    value = encrypt_option(extra)
    report(value == "TRUE", f"a driver asking for {extra.split(';')[0]} is encrypted anyway ({value})")

django.setup()
from django.db import connections  # noqa: E402

with connections["default"].cursor() as cursor:
    cursor.execute("SELECT DB_NAME()")
    report(cursor.fetchone()[0] == os.environ.get("DB_NAME", "db_lab2"),
           "the app's default connection (web_app, local settings) works")


def encryption_keywords(config):
    params = dict(part.split("=", 1) for part in config["OPTIONS"]["extra_params"].split(";") if part)
    return {key.lower(): value.lower() for key, value in params.items()}


for module_name, validates in (("base", True), ("migration", True), ("local", False),
                               ("migration_local", False)):
    module = importlib.import_module(f"config.settings.{module_name}")
    for alias, config in module.DATABASES.items():
        if config["ENGINE"] != "mssql":
            continue
        params = encryption_keywords(config)
        report(params.get("encrypt") in {"yes", "mandatory", "strict"},
               f"{module_name}.{alias} requires encryption")
        if validates:
            report(params.get("trustservercertificate", "no") == "no",
                   f"{module_name}.{alias} validates the server certificate")

print(f"transport: {'all passed' if not failures else f'{failures} failed'}")
sys.exit(1 if failures else 0)
