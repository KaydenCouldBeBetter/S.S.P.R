"""Isolated settings contract checks. The HTTP suite exercises the real driver."""

import json
from datetime import time
from unittest.mock import Mock, patch

from django.db import DatabaseError
from django.test import SimpleTestCase

from . import practice_settings as service
from .models import Role, StaffUser
from .practice_settings_views import PracticeSettingsForm

_VALUES = {
    "PracticeName": "Synthetic Practice",
    "TimeZone": "Eastern Standard Time",
    "OfficeOpen": time(8),
    "OfficeClose": time(17),
    "BpGoalSystolic": 140,
    "BpGoalDiastolic": 90,
    "FollowUpMonths": 6,
}


class PracticeSettingsTests(SimpleTestCase):
    def setUp(self):
        self.manager = StaffUser(pk=7, role_code=Role.PRACTICE_MANAGER)
        self.version = b"v" * 32

    def test_save_binds_actor_version_and_only_the_allowed_settings(self):
        with patch.object(service, "_execute") as execute:
            service.save_settings(self.manager, version=self.version, values=_VALUES)
        sql, params = execute.call_args.args
        self.assertIn("EXEC api.usp_PracticeSetting_Save", sql)
        self.assertNotIn(_VALUES["PracticeName"], sql)
        self.assertEqual(params[:2], (7, self.version))
        self.assertEqual(json.loads(params[2]), {
            **{key: str(value) for key, value in _VALUES.items()},
            "OfficeOpen": "08:00", "OfficeClose": "17:00",
        })

    def test_all_other_roles_are_refused_before_sql(self):
        with patch.object(service, "_execute") as execute:
            for role in Role:
                if role == Role.PRACTICE_MANAGER:
                    continue
                actor = StaffUser(pk=7, role_code=role)
                with self.subTest(role=role):
                    with self.assertRaises(service.SettingsRoleDenied):
                        service.read_settings(actor)
                    with self.assertRaises(service.SettingsRoleDenied):
                        service.save_settings(actor, version=self.version, values=_VALUES)
        execute.assert_not_called()

    def test_inactive_manager_is_refused_before_sql(self):
        self.manager.is_active = False
        with patch.object(service, "_execute") as execute:
            with self.assertRaises(service.SettingsDenied):
                service.read_settings(self.manager)
        execute.assert_not_called()

    def test_invalid_values_and_tampered_version_are_refused_before_sql(self):
        with patch.object(service, "_execute") as execute:
            for changes in (
                {"OtherSetting": "value"}, {"PracticeName": "🎵" * 61}, {"PracticeName": "Synthetic\0Name"},
                {"OfficeOpen": time(18)}, {"OfficeOpen": time(8, 0, 1)}, {"FollowUpMonths": 0},
                {"BpGoalDiastolic": 141}, {"BpGoalSystolic": 301}, {"BpGoalDiastolic": True},
                {"BpGoalSystolic": 89}, {"BpGoalSystolic": 201}, {"BpGoalDiastolic": 49}, {"BpGoalDiastolic": 131},
            ):
                with self.subTest(changes=changes):
                    with self.assertRaises(service.SettingsInvalid):
                        service.save_settings(self.manager, version=self.version, values=_VALUES | changes)
            with self.assertRaises(service.SettingsInvalid):
                service.save_settings(self.manager, version=b"short", values=_VALUES)
        execute.assert_not_called()

    def test_form_enforces_catalog_time_zone_and_cross_field_checks(self):
        data = _VALUES | {"version": self.version.hex(), "OfficeOpen": "08:00", "OfficeClose": "17:00"}
        zones = [_VALUES["TimeZone"]]
        self.assertTrue(PracticeSettingsForm(data, zones=zones).is_valid())
        form = PracticeSettingsForm(data | {
            "TimeZone": "Missing", "OfficeClose": "07:00", "BpGoalDiastolic": "141",
        }, zones=zones)
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), {"TimeZone", "OfficeClose", "BpGoalDiastolic"})

    def test_form_accepts_the_rpt2_goal_limits_and_refuses_values_beyond_them(self):
        data = _VALUES | {"version": self.version.hex(), "OfficeOpen": "08:00", "OfficeClose": "17:00"}
        zones = [_VALUES["TimeZone"]]
        for systolic, diastolic in ((90, 50), (200, 130)):
            with self.subTest(goal=(systolic, diastolic)):
                form = PracticeSettingsForm(data | {"BpGoalSystolic": systolic, "BpGoalDiastolic": diastolic}, zones=zones)
                self.assertTrue(form.is_valid(), form.errors)
        for field, value in (("BpGoalSystolic", 89), ("BpGoalSystolic", 201), ("BpGoalDiastolic", 49), ("BpGoalDiastolic", 131)):
            with self.subTest(field=field, value=value):
                self.assertEqual(set(PracticeSettingsForm(data | {field: value}, zones=zones).errors), {field})

    def test_bad_database_result_is_unavailable(self):
        with patch.object(service, "_execute", return_value=([(self.version,)], [], [], [], [])):
            with self.assertRaises(service.SettingsUnavailable):
                service.read_settings(self.manager)

    def test_late_stale_error_maps_to_a_typed_failure_with_no_driver_context(self):
        cursor = Mock(description=None)
        cursor.nextset.side_effect = DatabaseError("private diagnostic (50004) (SQLExecDirectW)")
        connection = Mock(in_atomic_block=False)
        connection.get_autocommit.return_value = True
        connection.cursor.return_value.__enter__ = Mock(return_value=cursor)
        connection.cursor.return_value.__exit__ = Mock(return_value=False)
        with patch.object(service, "connections", {"rt_manager": connection}):
            with self.assertRaises(service.SettingsStale) as caught:
                service.save_settings(self.manager, version=self.version, values=_VALUES)
        self.assertIsNone(caught.exception.__context__)
