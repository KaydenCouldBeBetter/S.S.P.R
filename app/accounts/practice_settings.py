"""Read and save practice settings using the Practice Manager connection."""

import json
from dataclasses import dataclass
from datetime import time

from django.core.exceptions import ImproperlyConfigured
from django.db import Error, connections
from django.utils.connection import ConnectionDoesNotExist
from django.views.decorators.debug import sensitive_variables

from patients.service import _ODBC_ERROR_NUMBER

from .models import Role, StaffUser

LABELS = {
    "PracticeName": "Practice name",
    "TimeZone": "Time zone",
    "OfficeOpen": "Office opens",
    "OfficeClose": "Office closes",
    "BpGoalSystolic": "BP goal, systolic",
    "BpGoalDiastolic": "BP goal, diastolic",
    "FollowUpMonths": "Follow-up due after",
}
RANGES = {"BpGoalSystolic": (90, 200), "BpGoalDiastolic": (50, 130), "FollowUpMonths": (1, 24)}
_READ_SQL = "EXEC api.usp_PracticeSetting_Get @ActingUserId = %s;"
_SAVE_SQL = """
EXEC api.usp_PracticeSetting_Save @ActingUserId = %s, @ExpectedVersion = %s, @Settings = %s;
"""
_READ_COLUMNS = (
    ("SettingsVersion",),
    ("SettingKey", "SettingValue"),
    ("TimeZone",),
    ("FirstName", "LastName", "Credentials"),
    ("SettingKey", "PreviousValue", "SettingValue", "ChangedAt", "ChangedBy"),
)


class SettingsError(Exception):
    """The settings operation could not finish."""


class SettingsDenied(SettingsError):
    """This actor cannot access practice settings."""


class SettingsRoleDenied(SettingsDenied):
    """The user's role was refused before SQL ran."""


class SettingsInvalid(SettingsError):
    """The submitted settings or version are malformed."""


class SettingsStale(SettingsError):
    """The version has changed since the form opened."""


class SettingsUnavailable(SettingsError):
    """SQL could not complete the operation or return the expected results."""


@dataclass(frozen=True)
class PracticeSettings:
    version: bytes
    values: dict
    zones: list
    providers: list
    changes: list


@sensitive_variables()
def require_manager(actor):
    if (
        not isinstance(actor, StaffUser) or not actor.is_authenticated or not actor.is_active
        or type(actor.pk) is not int or not 0 < actor.pk <= 2_147_483_647
    ):
        raise SettingsDenied()
    if actor.role_code != Role.PRACTICE_MANAGER:
        raise SettingsRoleDenied()
    return actor.pk


@sensitive_variables()
def _sql_failure(error):
    diagnostic = error.__cause__ or error
    number = getattr(diagnostic, "native_error", None)
    if number is None and diagnostic.args and isinstance(diagnostic.args[-1], str):
        match = _ODBC_ERROR_NUMBER.search(diagnostic.args[-1])
        if match:
            number = int(match[1])
    return {
        229: SettingsDenied, 50001: SettingsDenied, 50004: SettingsStale, 50006: SettingsInvalid,
    }.get(number, SettingsUnavailable)()


@sensitive_variables()
def _execute(statement, parameters, expected_columns=()):
    sets = []
    try:
        connection = connections["rt_manager"]
        if connection.in_atomic_block or not connection.get_autocommit():
            raise SettingsUnavailable()
        with connection.cursor() as cursor:
            cursor.execute(statement, parameters)
            while True:
                if cursor.description:
                    columns = tuple(column[0] for column in cursor.description)
                    sets.append((columns, cursor.fetchall()))
                if not cursor.nextset():
                    break
    except (ConnectionDoesNotExist, ImproperlyConfigured):
        failure = SettingsUnavailable()
    except Error as error:
        failure = _sql_failure(error)
    else:
        if tuple(columns for columns, _ in sets) == expected_columns:
            return [rows for _, rows in sets]
        failure = SettingsUnavailable()
    raise failure


@sensitive_variables()
def read_settings(actor):
    versions, settings, zones, providers, changes = _execute(_READ_SQL, (require_manager(actor),), _READ_COLUMNS)
    if len(versions) != 1 or not isinstance(versions[0][0], (bytes, bytearray, memoryview)):
        raise SettingsUnavailable()
    version = bytes(versions[0][0])
    values = dict(settings)
    if len(version) != 32 or len(settings) != len(LABELS) or values.keys() != LABELS.keys():
        raise SettingsUnavailable()
    return PracticeSettings(version, values, [row[0] for row in zones], providers, changes)


@sensitive_variables()
def encode_settings(values):
    if values.keys() != LABELS.keys():
        raise SettingsInvalid()
    name = values["PracticeName"]
    zone = values["TimeZone"]
    try:
        if (
            not isinstance(name, str) or not name or name != name.strip()
            or len(name.encode("utf-16-le")) > 240
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in name)
            or not isinstance(zone, str) or not zone or zone != zone.strip()
            or len(zone.encode("utf-16-le")) > 256
        ):
            raise SettingsInvalid()
    except UnicodeEncodeError:
        raise SettingsInvalid() from None

    for key, (low, high) in RANGES.items():
        if type(values[key]) is not int or not low <= values[key] <= high:
            raise SettingsInvalid()
    if values["BpGoalDiastolic"] >= values["BpGoalSystolic"]:
        raise SettingsInvalid()

    opens, closes = values["OfficeOpen"], values["OfficeClose"]
    for clock in (opens, closes):
        if type(clock) is not time or clock.second or clock.microsecond or clock.tzinfo is not None:
            raise SettingsInvalid()
    if opens >= closes:
        raise SettingsInvalid()

    payload = {key: str(value) for key, value in values.items()}
    payload["OfficeOpen"] = opens.isoformat(timespec="minutes")
    payload["OfficeClose"] = closes.isoformat(timespec="minutes")
    return json.dumps(payload, ensure_ascii=False)


@sensitive_variables()
def save_settings(actor, *, version, values):
    actor_id = require_manager(actor)
    if not isinstance(version, bytes) or len(version) != 32:
        raise SettingsInvalid()
    _execute(_SAVE_SQL, (actor_id, version, encode_settings(values)))
