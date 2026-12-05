"""End-to-end check that sign-in with an authenticator app works without an email column.

Drives the real allauth pages as the web_app database user, so it also shows that web_app's
permissions are enough. It writes accounts, so it runs only against db_lab2_test.
Run through scripts/setup_local.sh db_lab2_test.
"""
import os
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_signin writes test accounts and runs only with DB_NAME=db_lab2_test")

django.setup()

from allauth.mfa.models import Authenticator  # noqa: E402
from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from django.core.cache import cache  # noqa: E402
from django.db import DatabaseError, connections  # noqa: E402
from django.test import Client  # noqa: E402
from django.test.utils import setup_test_environment  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402

setup_test_environment()  # allows the test client's host name
failures = 0


def report(ok, text):
    global failures
    failures += 0 if ok else 1
    print(f"{'PASS' if ok else 'FAIL'} signin {text}")


def code_for(secret):
    return format_hotp_value(hotp_value(secret, int(time.time()) // 30))


def signed_in(client):
    return "_auth_user_id" in client.session


username = f"check_{secrets.token_hex(4)}"
password = secrets.token_urlsafe(24)
user = StaffUser.objects.create_user(
    username, password, role_code=Role.NURSE, first_name="Check", last_name="Account"
)
with connections["default"].cursor() as cursor:
    cursor.execute("SELECT USER_NAME()")
    report(cursor.fetchone()[0] == "web_app", "runs as the web_app database user")

columns = [c.name for c in connections["default"].introspection.get_table_description(
    connections["default"].cursor(), "StaffUser")]
report("email" not in columns, "StaffUser has no email column")

client = Client()
response = client.post("/accounts/login/", {"login": username, "password": password})
report(response.status_code == 302 and signed_in(client), "password sign-in works with a username")

response = client.get("/accounts/2fa/totp/activate/")
report(
    response.status_code == 302 and "reauthenticate" in response["Location"],
    "adding an authenticator asks for the password again",
)
client.post("/accounts/reauthenticate/", {"password": password})

response = client.get("/accounts/2fa/totp/activate/")
secret = client.session.get("mfa.totp.secret")
report(response.status_code == 200 and bool(secret), "authenticator setup page opens with no email")

response = client.post("/accounts/2fa/totp/activate/", {"code": code_for(secret)})
report(
    response.status_code == 302
    and Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).exists(),
    "authenticator app enrolls",
)

client.post("/accounts/logout/")
report(not signed_in(client), "sign-out ends the session")
cache.clear()  # allauth refuses to accept the same code twice; the enrollment just used this one

response = client.post("/accounts/login/", {"login": username, "password": password})
report(
    response.status_code == 302 and "2fa/authenticate" in response["Location"] and not signed_in(client),
    "password alone no longer signs in",
)
wrong = f"{(int(code_for(secret)) + 1) % 1_000_000:06d}"
client.post("/accounts/2fa/authenticate/", {"code": wrong})
report(not signed_in(client), "a wrong code is refused")
response = client.post("/accounts/2fa/authenticate/", {"code": code_for(secret)})
report(response.status_code == 302 and signed_in(client), "the right code completes sign-in")

before = StaffUser.objects.count()
Client().post("/accounts/signup/", {
    "username": f"{username}_x", "password1": password, "password2": password,
})
report(StaffUser.objects.count() == before, "public sign-up is closed")

try:
    StaffUser.objects.filter(pk=user.pk).update(role_code="Intruder")
    report(False, "an unknown role is rejected by the database")
except DatabaseError:
    report(True, "an unknown role is rejected by the database")

try:
    with connections["default"].cursor() as cursor:
        cursor.execute("DELETE FROM web.StaffUser WHERE id = %s", [user.pk])
    report(False, "web_app cannot delete an account")
except DatabaseError as error:
    report("permission was denied" in str(error), "web_app cannot delete an account")

StaffUser.objects.filter(pk=user.pk).update(is_active=False)
sys.exit(1 if failures else 0)
