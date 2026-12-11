from unittest.mock import patch

from django.contrib.auth.base_user import AbstractBaseUser
from django.test import SimpleTestCase

from .models import Role, StaffUser


class StaffUserSaveTests(SimpleTestCase):
    def saved_fields(self, user, **kwargs):
        with patch.object(AbstractBaseUser, "save") as parent_save:
            user.save(**kwargs)
        return parent_save.call_args.kwargs.get("update_fields")

    def test_full_save_of_an_existing_account_never_writes_the_role(self):
        # web_app is denied UPDATE on RoleCode, so Django's changepassword (a plain save()) must leave it out.
        user = StaffUser(pk=7, username="save_check", role_code=Role.NURSE)
        user._state.adding = False
        fields = self.saved_fields(user)
        self.assertNotIn("role_code", fields)
        self.assertIn("password", fields)
        self.assertIn("last_login", fields)

    def test_full_save_leaves_deferred_fields_unwritten(self):
        user = StaffUser(pk=9, username="deferred_check", role_code=Role.NURSE)
        user._state.adding = False
        with patch.object(StaffUser, "get_deferred_fields", return_value={"password", "is_active"}):
            fields = self.saved_fields(user)
        self.assertIn("username", fields)
        self.assertNotIn("password", fields)
        self.assertNotIn("is_active", fields)
        self.assertNotIn("role_code", fields)

    def test_new_accounts_and_named_fields_are_saved_as_asked(self):
        new = StaffUser(username="new_check", role_code=Role.NURSE)
        self.assertIsNone(self.saved_fields(new))
        existing = StaffUser(pk=8, username="named_check", role_code=Role.NURSE)
        existing._state.adding = False
        self.assertEqual(self.saved_fields(existing, update_fields=["password"]), ["password"])
