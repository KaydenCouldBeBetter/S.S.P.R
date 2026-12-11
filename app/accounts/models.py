"""web.StaffUser: one personal account per staff member (US-01, NFR-01).

Staff data only. Column names Django inherits stay lowercase; added fields use db_column to match
the T-SQL naming. See the data dictionary.
"""
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q

from .credentials import temporary_password_expired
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

    # Set by an admin reset only. A reset password stops working 24 hours later; see accounts/credentials.py.
    temporary_password_issued_at = DateTimeSecondsField(
        null=True, blank=True, db_column="TemporaryPasswordIssuedAt"
    )

    objects = StaffUserManager()

    def save(self, *args, **kwargs):
        # A role is set when the account is created and never changed in place: web_app is denied UPDATE on
        # RoleCode (database/50_grants.sql), so a full save of an existing account, such as Django's
        # changepassword command, writes every other loaded column (deferred ones stay unwritten, as in Django).
        if not self._state.adding and kwargs.get("update_fields") is None and not kwargs.get("force_insert"):
            deferred = self.get_deferred_fields()
            kwargs["update_fields"] = [
                f.attname for f in self._meta.concrete_fields
                if not f.primary_key and f.name != "role_code" and f.attname not in deferred
            ]
        super().save(*args, **kwargs)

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

    def check_password(self, raw_password):
        """An expired reset password fails exactly like a wrong one, so every sign-in path refuses it.

        Hashing runs first so an expired password can't be told apart by timing. The change-password
        forms check the hash directly, so a person already signed in can still replace it.
        """
        matches = super().check_password(raw_password)
        return matches and not temporary_password_expired(self)

    def clean(self):
        # Skip AbstractUser.clean(), which normalizes the email address that doesn't exist.
        AbstractBaseUser.clean(self)

    def email_user(self, *args, **kwargs):
        raise NotImplementedError("Staff accounts have no email address.")


class StaffLockoutWindow(models.Model):
    """Short-lived failed password timestamps for a normalized staff username."""

    username = models.CharField(max_length=150, primary_key=True)
    failures = models.JSONField(default=list)
    expires_at = models.DateTimeField(db_index=True)
    locked_until = models.DateTimeField(null=True, blank=True)


class StaffResetConfirmation(models.Model):
    """The latest open "Reset password" confirmation of one administrator for one account (US-05).

    Held in the database, not the session: the session backend saves the whole session on every request, so a
    stale save could bring an older nonce back. Opening the page replaces the row for that pair; submitting
    deletes it in the same transaction as the reset, and only if the nonce matches. Another account's row is
    never touched. The fingerprint is a digest of the password hash seen when the page was opened.
    """

    admin_id = models.IntegerField(db_column="AdminStaffUserId")
    target_id = models.IntegerField(db_column="TargetStaffUserId")
    nonce = models.CharField(max_length=24, db_column="Nonce")
    fingerprint = models.CharField(max_length=64, db_column="Fingerprint")
    issued_at = models.DateTimeField(db_column="IssuedAt")

    class Meta:
        db_table = "StaffResetConfirmation"
        constraints = [models.UniqueConstraint(fields=["admin_id", "target_id"], name="UQ_StaffResetConfirmation_Pair")]
