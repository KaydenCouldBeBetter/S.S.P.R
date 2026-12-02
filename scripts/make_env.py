"""Create .env with random local passwords. Never overwrites an existing .env and never prints values."""
import os
import secrets
import string
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALPHABET = string.ascii_letters + string.digits


def password(length=32):
    # Fixed prefix guarantees SQL Server's complexity rule; no quotes, ';' or braces,
    # so the value is safe inside T-SQL literals and ODBC connection strings.
    return "Aa1_" + "".join(secrets.choice(ALPHABET) for _ in range(length))


def main():
    names = [
        line.split("=", 1)[0]
        for line in (ROOT / ".env.example").read_text().splitlines()
        if "=" in line and not line.startswith("#")
    ]
    target = ROOT / ".env"
    if target.exists():
        print(".env already exists; left unchanged")
        return
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        for name in names:
            handle.write(f"{name}={password(60 if name == 'DJANGO_SECRET_KEY' else 32)}\n")
    print(f"wrote .env with {len(names)} random values (mode 600)")


if __name__ == "__main__":
    main()
