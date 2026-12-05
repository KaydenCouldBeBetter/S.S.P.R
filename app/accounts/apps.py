from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"
    # Django 6 defaults to bigint keys. web.StaffUser.id must be int so every
    # *StaffUserId foreign key in the T-SQL scripts matches it.
    default_auto_field = "django.db.models.AutoField"

    def ready(self):
        from . import audit  # noqa: F401
