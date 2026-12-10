"""Test the emergency-access hold functions on isolated SQLite (US-20).

Enke might ask what two simultaneous starts leave behind. One open hold: each start closes every other open hold of
the user inside the transaction that opens its own, after locking the user's row. SQLite can't run two at once, so
this runs the starts one after another with no session in between, which is what the lock reduces them to.
"""
import os
import secrets
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import django  # noqa: E402
from django.conf import settings  # noqa: E402

with patch.dict(os.environ, {"DJANGO_SECRET_KEY": secrets.token_urlsafe(60)}):
    from config.settings import common

settings.configure(
    **{name: value for name, value in vars(common).items() if name.isupper()},
    DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
)
django.setup()

from django.contrib.auth import logout  # noqa: E402
from django.db import DatabaseError, connection  # noqa: E402
from django.db.models import QuerySet  # noqa: E402
from django.test import RequestFactory, TransactionTestCase  # noqa: E402
from django.test.runner import DiscoverRunner  # noqa: E402

from accounts.models import Role, StaffUser  # noqa: E402
from clinical import break_glass_hold as holds  # noqa: E402
from clinical.vitals import VitalsUnavailable  # noqa: E402
from patients.models import BreakGlassHold  # noqa: E402


class BreakGlassHoldTests(TransactionTestCase):
    def setUp(self):
        self.nurse = StaffUser.objects.create_user("synthetic_nurse", role_code=Role.NURSE)
        self.assistant = StaffUser.objects.create_user("synthetic_ma", role_code=Role.MEDICAL_ASSISTANT)

    def open_ids(self, user):
        return sorted(BreakGlassHold.objects.filter(staff_user_id=user.pk, ended_at__isnull=True)
                      .values_list("break_glass_id", flat=True))

    def test_each_start_ends_every_other_open_hold_of_that_user_only(self):
        holds.open_hold(1, self.nurse.pk)
        holds.open_hold(2, self.assistant.pk)
        holds.open_hold(3, self.nurse.pk)
        holds.open_hold(4, self.nurse.pk)
        self.assertEqual(self.open_ids(self.nurse), [4])
        self.assertEqual(self.open_ids(self.assistant), [2])
        self.assertFalse(holds.is_open(1, self.nurse.pk))
        self.assertFalse(holds.is_open(3, self.nurse.pk))
        self.assertTrue(holds.is_open(4, self.nurse.pk))

    def test_a_holds_owner_is_part_of_the_check(self):
        holds.open_hold(1, self.nurse.pk)
        self.assertFalse(holds.is_open(1, self.assistant.pk))
        self.assertFalse(holds.close_hold(1, self.assistant.pk))
        self.assertTrue(holds.close_hold(1, self.nurse.pk))
        self.assertFalse(holds.close_hold(1, self.nurse.pk), "Closing twice changes nothing the second time.")
        self.assertFalse(holds.is_open(1, self.nurse.pk))

    def test_a_failed_start_changes_nothing_and_leaks_no_driver_detail(self):
        holds.open_hold(1, self.nurse.pk)
        with patch.object(QuerySet, "create", side_effect=DatabaseError("private driver detail")):
            with self.assertRaises(VitalsUnavailable) as caught:
                holds.open_hold(2, self.nurse.pk)
        self.assertIsNone(caught.exception.__cause__)
        self.assertIsNone(caught.exception.__context__)
        self.assertEqual(self.open_ids(self.nurse), [1], "The old hold must stay open when the new one can't be made.")
        self.assertFalse(BreakGlassHold.objects.filter(pk=2).exists())

    def test_the_start_locks_the_users_row_before_changing_holds(self):
        order = []
        original_lock = QuerySet.select_for_update
        original_update = QuerySet.update

        def lock(queryset, *args, **kwargs):
            order.append("lock")
            return original_lock(queryset, *args, **kwargs)

        def update(queryset, **kwargs):
            order.append("update")
            return original_update(queryset, **kwargs)

        with patch.object(QuerySet, "select_for_update", lock), patch.object(QuerySet, "update", update):
            holds.open_hold(1, self.nurse.pk)
        self.assertEqual(order[:2], ["lock", "update"])

    def test_signing_out_ends_the_users_open_holds_and_no_one_elses(self):
        holds.open_hold(1, self.nurse.pk)
        holds.open_hold(2, self.assistant.pk)
        request = RequestFactory().post("/")
        request.user = self.nurse
        request.session = self.client.session
        logout(request)
        self.assertEqual(self.open_ids(self.nurse), [])
        self.assertEqual(self.open_ids(self.assistant), [2])

    def test_a_failed_close_at_sign_out_does_not_break_sign_out(self):
        holds.open_hold(1, self.nurse.pk)
        request = RequestFactory().post("/")
        request.user = self.nurse
        request.session = self.client.session
        with patch.object(holds, "_holds", side_effect=DatabaseError("x")):
            logout(request)
        self.assertEqual(self.open_ids(self.nurse), [1])


if __name__ == "__main__":
    sys.exit(bool(DiscoverRunner(verbosity=2).run_tests([__name__])))
