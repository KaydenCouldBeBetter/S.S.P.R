"""Create .env.azure: new random secrets for the Azure deployment, separate from the local .env.

Never overwrites an existing file and never prints values. The values reach Azure only as App Service
application settings (scripts/azure_db.sh and docs/azure-deployment-plan.md).
"""
import os
from pathlib import Path

from make_env import password

ROOT = Path(__file__).resolve().parent.parent
NAMES = [
    "AZ_SQL_ADMIN_PASSWORD",   # the logical server's admin, used only by scripts/azure_db.sh
    "DB_DEPLOY_PASSWORD",
    "DB_WEB_APP_PASSWORD",
    "DB_RT_PROVIDER_PASSWORD", "DB_RT_NURSE_PASSWORD", "DB_RT_MA_PASSWORD", "DB_RT_FRONTDESK_PASSWORD",
    "DB_RT_BILLING_PASSWORD", "DB_RT_MANAGER_PASSWORD", "DB_RT_SYSADMIN_PASSWORD",
    "DJANGO_SECRET_KEY",
]


def main():
    target = ROOT / ".env.azure"
    if target.exists():
        print(".env.azure already exists; left unchanged")
        return
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        for name in NAMES:
            handle.write(f"{name}={password(60 if name == 'DJANGO_SECRET_KEY' else 32)}\n")
    print(f"wrote .env.azure with {len(NAMES)} random values (mode 600)")


if __name__ == "__main__":
    main()
