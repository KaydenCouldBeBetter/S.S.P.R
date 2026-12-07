"""web.StaffUser: one personal account per staff member (US-01, NFR-01).

Staff data only. Column names Django inherits stay lowercase; added fields use db_column to match
the T-SQL naming. See the data dictionary.
"""
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q

from .fields import DateTimeSecondsField, VarCharField


class Role(models.TextChoices):
    PROVIDER = "Provider", "Provider"
    NURSE = "Nurse", "Nurse"
    MEDICAL_ASSISTANT = "MedicalAssistant", "Medical Assistant"
    FRONT_DESK = "FrontDesk", "Front Desk"
    BILLING = "Billing", "Billing"
    PRACTICE_MANAGER = "PracticeManager", "Practice Manager"
    SYSTEM_ADMIN = "SystemAdmin", "System Admin"


class StaffUserManager(BaseUserManager):
    """Django's stock manager always passes an email argument, so it can't be used without the column."""

    use_in_migrations = True

    def create_user(self, username, password=None, *, role_code, **extra_fields):
        if not username:
            raise ValueError("A username is required")
        if role_code not in Role.values:
            raise ValueError("A valid role is required")
        user = self.model(
            username=self.model.normalize_username(username), role_code=role_code, **extra_fields
        )
        user.set_password(password)  # None stores an unusable password
        user.save(using=self._db)
        return user

    def create_superuser(self, *args, **kwargs):
        raise NotImplementedError("There are no superusers: Django admin is not installed.")


class StaffUser(AbstractUser):
    email = None  # not collected (D5)

    role_code = VarCharField("role", max_length=20, choices=Role.choices, db_column="RoleCode")
    credentials = VarCharField(max_length=10, null=True, blank=True, db_column="Credentials")
    is_active = models.BooleanField("active", default=True, db_default=True)
    disabled_at = DateTimeSecondsField(null=True, blank=True, db_column="DisabledAt")
    disabled_by = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", db_column="DisabledByStaffUserId",
    )
    must_change_password = models.BooleanField(
        default=False, db_default=False, db_column="MustChangePassword"
    )

    objects = StaffUserManager()

    EMAIL_FIELD = None
    REQUIRED_FIELDS = ["role_code"]

    class Meta:
        db_table = "StaffUser"
        constraints = [
            models.CheckConstraint(
                condition=Q(role_code__in=Role.values), name="CK_StaffUser_RoleCode"
            ),
            models.CheckConstraint(
                condition=Q(is_staff=False) & Q(is_superuser=False),
                name="CK_StaffUser_NoSuperuser",
            ),
        ]

    def clean(self):
        # Skip AbstractUser.clean(), which normalizes the email address that doesn't exist.
        AbstractBaseUser.clean(self)


class StaffLockoutWindow(models.Model):
    """Short-lived failed password timestamps for a normalized staff username."""

    username = models.CharField(max_length=150, primary_key=True)
    failures = models.JSONField(default=list)
    expires_at = models.DateTimeField(db_index=True)
    locked_until = models.DateTimeField(null=True, blank=True)

    def email_user(self, *args, **kwargs):
        raise NotImplementedError("Staff accounts have no email address.")
