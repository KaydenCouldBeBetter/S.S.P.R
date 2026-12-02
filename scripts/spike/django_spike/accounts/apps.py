from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"
    # Django 6 defaults to bigint keys. The design needs web.StaffUser.id to be int
    # so every *StaffUserId foreign key in the T-SQL scripts matches.
    default_auto_field = "django.db.models.AutoField"
