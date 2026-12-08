"""Verify the settings page with real MFA, CSRF, SQL execution and ledger reads."""

import os
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.validation_local")
if os.environ.get("DB_NAME") not in {"db_lab2_test", "db_lab2_gap"}:
    sys.exit("Practice settings checks require a disposable lab database.")

import django

django.setup()

from django.urls import reverse

from accounts.models import Role
from front_desk_fixtures import browser_post, check, events, query, sign_in

url = reverse("practice_settings")
manager, client = sign_in(Role.PRACTICE_MANAGER, url)
response = client.get(url)
check(response.status_code == 200 and "no-store" in response["Cache-Control"]
      and b"DB Lab 2" in response.content and b"Providers" in response.content,
      "manager opens private practice settings with the provider list")
version = re.search(rb'name="version" value="([0-9a-f]{64})"', response.content)
check(version is not None, "renders the settings snapshot version")
baseline = dict(query("SELECT SettingKey, SettingValue FROM app.PracticeSetting"))
name = f"Synthetic Practice {secrets.token_hex(6)}"
data = {**baseline, "PracticeName": name, "version": version[1].decode()}
check(client.post(url, data).status_code == 403, "requires CSRF to save settings")
invalid = browser_post(client, url, **(data | {"OfficeOpen": "23:00", "OfficeClose": "01:00"}))
check(invalid.status_code == 400 and dict(query("SELECT SettingKey, SettingValue FROM app.PracticeSetting")) == baseline,
      "rejects invalid paired office hours without changing settings")
saved = browser_post(client, url, **data)
check(saved.status_code == 302 and saved.url == url, "saves settings with a redirect")
try:
    page = client.get(url)
    check(page.status_code == 200 and b"Practice settings saved." in page.content and name.encode() in page.content
          and b"DB Lab 2" in page.content and b"Recent changes" in page.content,
          "reloads the saved practice name and history with the app name intact")
    check(browser_post(client, url, **data).status_code == 409, "rejects an older copy of the settings form")
    check([row for row in events(manager) if row[0] == "Update"]
          == [("Update", "Success", "PracticeSetting", None, None, None, None)],
          "records exactly one minimal settings update")
finally:
    page = client.get(url)
    current_version = re.search(rb'name="version" value="([0-9a-f]{64})"', page.content)
    check(current_version is not None and browser_post(client, url, **baseline, version=current_version[1].decode()).status_code == 302,
          "restores the previous values through the audited save")

desk, denied_client = sign_in(Role.FRONT_DESK, reverse("patients:search"))
denied_client.get(reverse("patients:search"))
check(denied_client.get(url).status_code == 403 and browser_post(denied_client, url, **data).status_code == 403,
      "denies a Front Desk read and save")
check([row for row in events(desk) if row[0] == "AccessDenied"]
      == [("AccessDenied", "Denied", "PracticeSettings", None, None, None, "127.0.0.1")] * 2,
      "writes one patient-free audit event per refused settings request")
