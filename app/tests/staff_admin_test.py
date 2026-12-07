"""Test the staff-admin services on isolated SQLite, with a transactional audit stand-in."""

import os
import secrets
import sys
from datetime import timedelta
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

from allauth.core.internal import ratelimit  # noqa: E402
from axes.models import AccessAttempt  # noqa: E402
from django.contrib.auth.models import AnonymousUser  # noqa: E402
from django.core.cache import cache  # noqa: E402
from django.db import DatabaseError, connection, transaction  # noqa: E402
from django.db.models import QuerySet  # noqa: E402
from django.test import RequestFactory, SimpleTestCase, TransactionTestCase  # noqa: E402
from django.test.runner import DiscoverRunner  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts.audit import normalize_attempted_username  # noqa: E402
from accounts.forms import StaffAccountCreateForm  # noqa: E402
from accounts.models import Role, StaffLockoutWindow, StaffUser  # noqa: E402
from accounts.staff_admin import (  # noqa: E402
    StaffAccountNotFound,
    StaffAdminDenied,
    StaffAdminInvalid,
    StaffAdminUnavailable,
    create_staff_account,
    disable_staff_account,
    unlock_staff_account,
)


class StaffAdminTests(TransactionTestCase):
    def setUp(self):
        self.admin = StaffUser.objects.create_user("synthetic_admin", role_code=Role.SYSTEM_ADMIN)
        self.target = StaffUser.objects.create_user("Synthetic_Nurse", role_code=Role.NURSE)
        self.request = self.request_for(self.admin)
        self.audit_attempts = []
        self.fail_audit = False
        with connection.cursor() as cursor:
            cursor.execute(
                "CREATE TABLE test_staff_audit (event TEXT, outcome TEXT, actor INTEGER, "
                "object_type TEXT, target INTEGER, peer_ip TEXT)"
            )
        self.addCleanup(self.drop_audit_table)
        self.create_cursor = connection.create_cursor
        self.enterContext(patch.object(connection, "create_cursor", self.audit_capable_cursor))
        self.enterContext(connection.execute_wrapper(self.audit_sql))

    def request_for(self, user):
        request = RequestFactory().post("/", REMOTE_ADDR="192.0.2.1")
        request.user = user
        return request

    def drop_audit_table(self):
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE test_staff_audit")

    def audit_capable_cursor(self, name=None):
        cursor = self.create_cursor(name)
        cursor.nextset = self.audit_nextset
        return cursor

    def audit_sql(self, execute, sql, params, many, context):
        if sql.startswith("EXEC audit.usp_LogSecurityEvent"):
            self.assertTrue(connection.in_atomic_block)
            self.assertEqual(
                sql, "EXEC audit.usp_LogSecurityEvent @EventType=%s, @Outcome=%s, "
                "@StaffUserId=%s, @ObjectType=%s, @ObjectId=%s, @ClientIp=%s;"
            )
            self.audit_attempts.append(params)
            sql = "INSERT INTO test_staff_audit VALUES (%s, %s, %s, %s, %s, %s)"
        return execute(sql, params, many, context)

    def audit_nextset(self):
        if self.fail_audit:
            raise DatabaseError("synthetic private driver diagnostics")
        return None

    def audit_rows(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM test_staff_audit ORDER BY rowid")
            return cursor.fetchall()

    def seed_attempts(self, user, ip_address="192.0.2.2"):
        now = timezone.now()
        expiry = now + timedelta(minutes=10)
        StaffLockoutWindow.objects.create(
            username=normalize_attempted_username(user.username),
            failures=[now.timestamp()] * 5,
            expires_at=expiry,
            locked_until=expiry,
        )
        AccessAttempt.objects.create(username=user.username, ip_address=ip_address, failures_since_start=5)

    def assert_unavailable(self, call, **kwargs):
        with self.assertRaisesMessage(
            StaffAdminUnavailable, "Staff administration is temporarily unavailable."
        ) as caught:
            call(self.request, **kwargs)
        self.assertIsNone(caught.exception.__context__)
        self.assertIsNone(caught.exception.__cause__)

    def test_create_commits_one_role_hash_flag_and_audit_before_handoff(self):
        created = create_staff_account(
            self.request, username="  ＳＹＮＴＨＥＴＩＣ_ＰＲＯＶＩＤＥＲ  ", role_code=Role.PROVIDER,
            first_name="Synthetic", last_name="Fixture", credentials="MD",
        )
        password = created.take_temporary_password()
        self.assertFalse(connection.in_atomic_block)
        self.assertGreaterEqual(len(password), 32)
        self.assertFalse(password in repr(created), "The claimed credential appeared in repr.")
        self.assertIsNone(created.take_temporary_password())
        account = StaffUser.objects.get(pk=created.staff_id)
        self.assertEqual(account.username, "synthetic_provider")
        self.assertEqual(account.role_code, Role.PROVIDER)
        self.assertEqual(
            (account.first_name, account.last_name, account.credentials), ("Synthetic", "Fixture", "MD")
        )
        self.assertTrue(account.is_active)
        self.assertTrue(account.must_change_password)
        self.assertFalse(account.is_staff)
        self.assertFalse(account.is_superuser)
        self.assertFalse(account.password == password, "The database stored a plaintext credential.")
        self.assertTrue(account.check_password(password))
        self.assertEqual(
            self.audit_rows(), [("AccountCreated", "Success", self.admin.pk, "StaffUser", account.pk, "192.0.2.1")]
        )

    def test_handoff_repr_redacts_the_unclaimed_password(self):
        created = create_staff_account(self.request, username="synthetic_new", role_code=Role.BILLING, credentials="")
        representation = repr(created)
        self.assertFalse(created.take_temporary_password() in representation, "The credential appeared in repr.")

    def test_create_rejects_invalid_details_and_normalized_duplicate_without_generating_a_password(self):
        with patch("accounts.staff_admin.token_urlsafe") as generate:
            for username, role in (
                ("synthetic_new", [Role.NURSE, Role.PROVIDER]),
                ("synthetic_new", "systemadmin"),
                ("synthetic_new", ""),
                ("  ", Role.NURSE),
                ("synthetic/new", Role.NURSE),
                ("𐐀" * 76, Role.NURSE),
                ("ＳＹＮＴＨＥＴＩＣ＿ＮＵＲＳＥ", Role.NURSE),
            ):
                with self.subTest(username=username, role=role), self.assertRaises(StaffAdminInvalid):
                    create_staff_account(self.request, username=username, role_code=role)
            generate.assert_not_called()
        self.assertEqual(StaffUser.objects.count(), 2)
        self.assertEqual(self.audit_attempts, [])

    def test_duplicate_insert_leaves_one_account_and_retry_finds_the_existing_username(self):
        args = {"username": "synthetic_race", "role_code": Role.BILLING}
        created = create_staff_account(self.request, **args)
        with patch.object(QuerySet, "exists", return_value=False):
            self.assert_unavailable(create_staff_account, **args)
        with self.assertRaisesMessage(StaffAdminInvalid, "That username is already in use."):
            create_staff_account(self.request, **args)
        self.assertEqual(StaffUser.objects.get(username=args["username"]).pk, created.staff_id)
        self.assertEqual(len(self.audit_rows()), 1)

    def test_disable_records_actor_and_time_once(self):
        self.assertTrue(disable_staff_account(self.request, target_id=self.target.pk))
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_active)
        self.assertEqual(self.target.disabled_by_id, self.admin.pk)
        disabled_at = self.target.disabled_at
        self.assertIsNotNone(disabled_at)
        self.assertFalse(disable_staff_account(self.request, target_id=self.target.pk))
        self.target.refresh_from_db()
        self.assertEqual(self.target.disabled_at, disabled_at)
        self.assertEqual(
            self.audit_rows(), [("AccountDisabled", "Success", self.admin.pk, "StaffUser", self.target.pk, "192.0.2.1")]
        )

    def test_unlock_clears_only_target_password_attempts_and_preserves_mfa_throttle(self):
        self.seed_attempts(self.target)
        AccessAttempt.objects.create(
            username=self.target.username, ip_address="192.0.2.3", failures_since_start=1
        )
        self.seed_attempts(self.admin)
        self.addCleanup(cache.clear)
        key = f"mfa-auth-user-{self.target.pk}"
        request = self.request_for(self.target)
        usage = ratelimit.consume(request, app="allauth.account", action="login_failed", key=key)
        cached_limits = {item.cache_key: cache.get(item.cache_key) for item in usage.usage}
        self.assertTrue(cached_limits)

        self.assertTrue(unlock_staff_account(self.request, target_id=self.target.pk))
        self.assertFalse(unlock_staff_account(self.request, target_id=self.target.pk))
        self.assertEqual(list(StaffLockoutWindow.objects.values_list("username", flat=True)), [self.admin.username])
        self.assertEqual(list(AccessAttempt.objects.values_list("username", flat=True)), [self.admin.username])
        self.assertEqual(cache.get_many(cached_limits), cached_limits)
        self.assertEqual(
            self.audit_rows(), [("AccountChanged", "Success", self.admin.pk, "StaffUnlock", self.target.pk, "192.0.2.1")]
        )

    def test_role_denials_and_stale_actor_leave_everything_unchanged(self):
        self.seed_attempts(self.target)
        manager = StaffUser.objects.create_user("synthetic_manager", role_code=Role.PRACTICE_MANAGER)
        inactive = StaffUser.objects.create_user("synthetic_inactive", role_code=Role.SYSTEM_ADMIN, is_active=False)
        stale_admin = StaffUser.objects.create_user("synthetic_stale", role_code=Role.SYSTEM_ADMIN)
        StaffUser.objects.filter(pk=stale_admin.pk).update(role_code=Role.NURSE)
        StaffUser.objects.filter(pk=self.admin.pk).update(is_active=False)
        for actor in (AnonymousUser(), self.target, manager, inactive, stale_admin, self.admin):
            request = self.request_for(actor)
            with self.subTest(actor=actor):
                with self.assertRaises(StaffAdminDenied):
                    create_staff_account(request, username="synthetic_denied", role_code=Role.NURSE)
                with self.assertRaises(StaffAdminDenied):
                    disable_staff_account(request, target_id=self.target.pk)
                with self.assertRaises(StaffAdminDenied):
                    unlock_staff_account(request, target_id=self.target.pk)
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_active)
        self.assertEqual(StaffLockoutWindow.objects.count(), 1)
        self.assertEqual(AccessAttempt.objects.count(), 1)
        self.assertEqual(self.audit_attempts, [])

    def test_missing_and_invalid_targets_do_not_reset_attempts(self):
        self.seed_attempts(self.target)
        for target_id in (None, "2", True, 0, 2**31, self.target.pk + 100):
            with self.subTest(target_id=target_id):
                with self.assertRaises(StaffAccountNotFound):
                    unlock_staff_account(self.request, target_id=target_id)
                with self.assertRaises(StaffAccountNotFound):
                    disable_staff_account(self.request, target_id=target_id)
        self.assertEqual(StaffLockoutWindow.objects.count(), 1)
        self.assertEqual(AccessAttempt.objects.count(), 1)
        self.assertEqual(self.audit_attempts, [])

    def test_blank_legacy_username_does_not_reset_every_account(self):
        self.seed_attempts(self.target)
        legacy = StaffUser.objects.create(username="", role_code=Role.NURSE)
        self.assertFalse(unlock_staff_account(self.request, target_id=legacy.pk))
        self.assertEqual(StaffLockoutWindow.objects.count(), 1)
        self.assertEqual(AccessAttempt.objects.count(), 1)
        self.assertEqual(self.audit_attempts, [])

    def test_late_audit_failure_rolls_back_each_mutation_and_the_audit(self):
        self.seed_attempts(self.target)
        self.fail_audit = True
        args = {"username": "synthetic_rollback", "role_code": Role.BILLING}
        self.assert_unavailable(create_staff_account, **args)
        self.assert_unavailable(disable_staff_account, target_id=self.target.pk)
        self.assert_unavailable(unlock_staff_account, target_id=self.target.pk)

        self.assertFalse(StaffUser.objects.filter(username=args["username"]).exists())
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_active)
        self.assertIsNone(self.target.disabled_at)
        self.assertIsNone(self.target.disabled_by_id)
        self.assertEqual(StaffLockoutWindow.objects.count(), 1)
        self.assertEqual(AccessAttempt.objects.count(), 1)
        self.assertEqual(self.audit_rows(), [])
        self.assertEqual(
            [attempt[0] for attempt in self.audit_attempts], ["AccountCreated", "AccountDisabled", "AccountChanged"]
        )

        self.fail_audit = False
        self.assertIsNotNone(create_staff_account(self.request, **args).take_temporary_password())
        self.assertTrue(disable_staff_account(self.request, target_id=self.target.pk))
        self.assertTrue(unlock_staff_account(self.request, target_id=self.target.pk))
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_active)
        self.assertEqual(len(self.audit_rows()), 3)

    def test_commit_failure_does_not_return_a_handoff(self):
        args = {"username": "synthetic_failed_commit", "role_code": Role.BILLING}
        with patch.object(connection, "commit", side_effect=DatabaseError("synthetic private diagnostics")):
            self.assert_unavailable(create_staff_account, **args)
        self.assertFalse(StaffUser.objects.filter(username=args["username"]).exists())
        self.assertEqual(self.audit_rows(), [])
        self.assertIsNotNone(create_staff_account(self.request, **args).take_temporary_password())

    def test_outer_transaction_is_refused_before_credential_generation(self):
        with transaction.atomic(), patch("accounts.staff_admin.token_urlsafe") as generate:
            self.assert_unavailable(create_staff_account, username="synthetic_nested", role_code=Role.NURSE)
            self.assert_unavailable(disable_staff_account, target_id=self.target.pk)
            self.assert_unavailable(unlock_staff_account, target_id=self.target.pk)
            generate.assert_not_called()
        self.assertEqual(self.audit_attempts, [])


class StaffAccountCreateFormTests(SimpleTestCase):
    def test_accepts_one_role_and_excludes_caller_supplied_password(self):
        form = StaffAccountCreateForm({
            "first_name": "Synthetic", "last_name": "Example", "username": "synthetic_new_staff",
            "role_code": Role.NURSE, "password": "ignored",
        })
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["role_code"], Role.NURSE)
        self.assertNotIn("password", form.cleaned_data)

    def test_requires_an_explicit_role_from_the_seven_existing_roles(self):
        for role in ("", "Nurse,Provider", "Administrator"):
            with self.subTest(role=role):
                form = StaffAccountCreateForm({
                    "first_name": "Synthetic", "last_name": "Example",
                    "username": "synthetic_new_staff", "role_code": role,
                })
                self.assertFalse(form.is_valid())
                self.assertIn("role_code", form.errors)


if __name__ == "__main__":
    sys.exit(bool(DiscoverRunner(verbosity=2).run_tests([__name__])))
