"""Django side of the spike.

  seed   create three synthetic staff accounts (as deploy)
  check  C and L: each alias connects as its own user and gets only its own permissions
"""
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "settings")
import django  # noqa: E402

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.db import DatabaseError, connections  # noqa: E402

User = get_user_model()
failures = 0


def report(ok, check, text):
    global failures
    failures += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'} {check} {text}")


def run(alias, query, params=()):
    with connections[alias].cursor() as cursor:
        cursor.execute(query, params)
        rows = cursor.fetchall() if cursor.description else []
        while cursor.nextset():
            pass
        return rows


def refused(alias, query, params=(), expect="permission was denied"):
    try:
        run(alias, query, params)
    except DatabaseError as error:
        return expect.lower() in str(error).lower()
    return False


def seed():
    for username, role, active in (
        ("spike_nurse", "Nurse", True),
        ("spike_frontdesk", "FrontDesk", True),
        ("spike_disabled", "Nurse", False),
    ):
        user = User(username=username, role_code=role, is_active=active)
        user.set_unusable_password()
        user.save(using="deploy")
    print("seeded 3 synthetic accounts")


def check():
    for alias, expected in (
        ("default", "web_app"), ("deploy", "deploy"),
        ("rt_nurse", "rt_nurse"), ("rt_frontdesk", "rt_frontdesk"),
    ):
        actual = run(alias, "SELECT USER_NAME()")[0][0]
        report(actual == expected, "C/L", f"alias {alias} signs in as contained user {actual}")

    # Prove which driver is really in use, so a pass can't silently fall back.
    wanted = "mssql_python" if os.environ.get("SPIKE_PYTHON_DRIVER") else "pyodbc"
    module = type(connections["rt_nurse"].connection).__module__
    report(module.startswith(wanted), "L/M", f"connection object comes from {module}")

    nurse = User.objects.get(username="spike_nurse")
    desk = User.objects.get(username="spike_frontdesk")
    report(True, "L", "web_app reads accounts through the ORM")

    call = "EXEC api.usp_Spike_ReadItems @ActingUserId = %s"
    report(len(run("rt_nurse", call, [nurse.pk])) == 1, "L", "rt_nurse runs the procedure with a parameter")
    report(refused("rt_nurse", "SELECT * FROM clinical.SpikeItem"), "L", "rt_nurse direct SELECT refused")
    report(refused("rt_nurse", "SELECT * FROM web.StaffUser"), "L", "rt_nurse cannot read accounts")
    report(refused("rt_frontdesk", call, [desk.pk]), "L", "rt_frontdesk cannot execute the nurse procedure")
    report(refused("default", "SELECT * FROM clinical.SpikeItem"), "L", "web_app cannot read clinical tables")

    count = "SELECT COUNT(*) FROM audit.SpikeAudit WHERE Outcome = %s"
    before = run("deploy", count, ["Denied"])[0][0]
    denied = refused("rt_nurse", call, [desk.pk], expect="Access denied")
    after = run("deploy", count, ["Denied"])[0][0]
    report(denied and after == before + 1, "H/L", "denial raised through Django still leaves its audit row")


if __name__ == "__main__":
    {"seed": seed, "check": check}[sys.argv[1]]()
    sys.exit(1 if failures else 0)
