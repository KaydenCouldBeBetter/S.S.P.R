"""End-to-end check that sign-in with an authenticator app works without an email column.

Drives the real allauth pages as the web_app database user, so it also shows that web_app's
permissions are enough. It writes accounts, so it runs only against db_lab2_test.
Run through scripts/setup_local.sh db_lab2_test.
"""
import os
import secrets
import sys
import time
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")

import django  # noqa: E402

if os.environ.get("DB_NAME") != "db_lab2_test":
    sys.exit("check_signin writes test accounts and runs only with DB_NAME=db_lab2_test")

django.setup()

from allauth.mfa.models import Authenticator  # noqa: E402
from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value  # noqa: E402
from axes.handlers.proxy import AxesProxyHandler  # noqa: E402
from django.conf import settings  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402
from django.contrib.sessions.models import Session  # noqa: E402
from django.db import DatabaseError, connections  # noqa: E402
from django.test import Client, override_settings  # noqa: E402
from django.test.utils import setup_test_environment  # noqa: E402
from django.urls import reverse  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts.audit import SESSION_LAST_ACTIVE, SESSION_STARTED_AT  # noqa: E402
from accounts.encryption import decrypt_mfa_secret  # noqa: E402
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

report("deploy" not in connections.databases, "serving settings exclude the deployment connection")

columns = [c.name for c in connections["default"].introspection.get_table_description(
    connections["default"].cursor(), "StaffUser")]
report("email" not in columns, "StaffUser has no email column")

client = Client()
response = client.post("/accounts/login/", {"login": username, "password": password})
report(
    response.status_code == 302 and signed_in(client)
    and response["Location"] == reverse("mfa_activate_totp"),
    "username and password start enrollment",
)
response = client.get(reverse("account_change_password"))
report(
    response.status_code == 302 and response["Location"] == reverse("mfa_activate_totp"),
    "password-only session cannot access other signed-in pages",
)

response = client.get("/accounts/2fa/totp/activate/")
report(
    response.status_code == 302 and "reauthenticate" in response["Location"],
    "adding an authenticator asks for the password again",
)
client.post("/accounts/reauthenticate/", {"password": password})

response = client.get("/accounts/2fa/totp/activate/")
secret = client.session.get("mfa.totp.secret")
report(response.status_code == 200 and bool(secret), "authenticator setup page opens with no email")

session_row = Session.objects.get(pk=client.session.session_key)
with override_settings(SESSION_SERIALIZER="django.contrib.sessions.serializers.JSONSerializer"):
    report(
        bool(secret) and not SessionStore().decode(session_row.session_data),
        "the normal JSON serializer cannot read the encrypted setup session",
    )
response = client.post("/accounts/2fa/totp/activate/", {"code": code_for(secret)})
totp = Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).first()
report(
    response.status_code == 302 and totp is not None
    and totp.data["secret"] != secret and decrypt_mfa_secret(totp.data["secret"]) == secret,
    "confirmed enrollment stores an encrypted authenticator secret",
)

client.post("/accounts/logout/")
report(not signed_in(client), "sign-out ends the session")

response = client.post("/accounts/login/", {"login": username, "password": password})
report(
    response.status_code == 302 and "2fa/authenticate" in response["Location"] and not signed_in(client),
    "password alone no longer signs in",
)
client.post("/accounts/2fa/authenticate/", {"code": "invalid"})
report(not signed_in(client), "a wrong code is refused")
response = client.post("/accounts/2fa/authenticate/", {"code": code_for(secret)})
report(response.status_code == 302 and signed_in(client), "the right code completes sign-in")

response = client.get(reverse("mfa_index"))
report(response.status_code == 200, "MFA verification opens protected pages")
client.post(reverse("mfa_deactivate_totp"))
report(
    Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).exists(),
    "ordinary staff cannot remove their authenticator",
)

session = client.session
started, old_key = session[SESSION_STARTED_AT], session.session_key
session[SESSION_LAST_ACTIVE] = time.time() - settings.STAFF_IDLE_LOCK_SECONDS - 1
session.save()
response = client.get(reverse("mfa_index"))
report(response.status_code == 302 and response.url.startswith(reverse("session_lock") + "?"),
       "an idle session returns the Wave A lock screen")
report(b"Screen locked" in client.get(response.url).content, "lock screen renders for the verified session")
response = client.post(reverse("session_lock"), {"password": password, "next": reverse("mfa_index")})
report(response.status_code == 302 and response.url == reverse("mfa_index") and signed_in(client),
       "password unlocks a verified session and returns to the previous page")
report(client.session.session_key != old_key and client.session[SESSION_STARTED_AT] == started
       and not Session.objects.filter(session_key=old_key).exists(),
       "unlock rotates the session and preserves the original deadline")
report(client.get(reverse("mfa_index")).status_code == 200, "unlocked session opens the protected page")

session_key = client.session.session_key
report(
    Session.objects.get(pk=session_key).expire_date
    <= timezone.now() + timedelta(seconds=settings.SESSION_COOKIE_AGE),
    "signed-in session has a bounded server expiry",
)
Session.objects.filter(pk=session_key).update(expire_date=timezone.now())
response = client.get(reverse("mfa_index"))
report(
    response.status_code == 302 and reverse("account_login") in response["Location"]
    and not signed_in(client),
    "an expired session requires sign-in",
)

recovery = Authenticator.objects.get(user=user, type=Authenticator.Type.RECOVERY_CODES)
recovery_code = recovery.wrap().get_unused_codes()[0]
client.post(reverse("account_login"), {"login": username, "password": password})
response = client.post(reverse("mfa_authenticate"), {"code": recovery_code})
report(response.status_code == 302 and signed_in(client), "recovery code completes sign-in")
recovery.refresh_from_db()
report(recovery_code not in recovery.wrap().get_unused_codes(), "recovery code is consumed")

with override_settings(AXES_FAILURE_LIMIT=5, AXES_COOLOFF_TIME=timedelta(minutes=15)):
    for number in range(1, 5):
        attempt = Client(REMOTE_ADDR=f"192.0.2.{number}").post(
            reverse("account_login"), {"login": username, "password": "invalid"}
        )
        report(attempt.status_code != 429, f"password failure {number} does not lock the account")
    lockout_client = Client(REMOTE_ADDR="192.0.2.5")
    response = lockout_client.post(reverse("account_login"), {"login": username, "password": "invalid"})
    report(response.status_code == 429, "fifth password failure locks the account across peer addresses")
    response = lockout_client.post(reverse("account_login"), {"login": username, "password": password})
    report(response.status_code == 429 and not signed_in(lockout_client), "locked account refuses the correct password")
    AxesProxyHandler.reset_attempts(username=username)

StaffUser.objects.filter(pk=user.pk).update(is_active=False)
response = client.get(reverse("mfa_index"))
report(response.status_code == 302 and not signed_in(client), "disabling staff revokes an open session")
response = Client(REMOTE_ADDR="192.0.2.13").post(
    reverse("account_login"), {"login": username, "password": password}
)
report(
    response.status_code == 302 and "inactive" in response["Location"],
    "disabled staff cannot sign in",
)

before = StaffUser.objects.count()
Client().post("/accounts/signup/", {
    "username": f"{username}_x", "password1": password, "password2": password,
})
report(StaffUser.objects.count() == before, "public sign-up is closed")

try:
    StaffUser.objects.filter(pk=user.pk).update(role_code="Intruder")
    report(False, "web_app cannot change a role, even to an unknown one")
except DatabaseError:
    report(True, "web_app cannot change a role, even to an unknown one")

try:
    with connections["default"].cursor() as cursor:
        cursor.execute("DELETE FROM web.StaffUser WHERE id = %s", [user.pk])
    report(False, "web_app cannot delete an account")
except DatabaseError as error:
    report("permission was denied" in str(error), "web_app cannot delete an account")

sys.exit(1 if failures else 0)
