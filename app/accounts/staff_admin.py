"""US-01, US-02, US-04 and US-05 mutations through Django's web_app connection."""

from datetime import timedelta
from functools import wraps
from secrets import token_urlsafe

from allauth.mfa.models import Authenticator
from axes.handlers.proxy import AxesProxyHandler
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import DEFAULT_DB_ALIAS, Error, connections, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.debug import sensitive_variables

from .audit import client_ip
from .credentials import now as credential_now, password_fingerprint, temporary_password_expires_at
from .models import Role, StaffResetConfirmation, StaffUser
from .staff_passwords import readable_password

_UNAVAILABLE = "Staff administration is temporarily unavailable."


class StaffAdminDenied(Exception):
    """The current account cannot administer staff."""


class StaffAdminInvalid(Exception):
    """The supplied account details are invalid or the username is taken."""


class StaffAccountNotFound(Exception):
    """The target staff account could not be found."""


class StaffAdminConflict(Exception):
    """The account changed after the administrator confirmed the action."""


class StaffAdminUnavailable(Exception):
    """The service could not confirm the audited change."""


class CreatedStaffAccount:
    """The account ID and a one-time, in-memory credential handoff (new account or reset).

    `expires_at` is the deadline of a reset password; a new account's password has none.
    """

    __slots__ = ("staff_id", "_temporary_password", "expires_at")

    @sensitive_variables("temporary_password")
    def __init__(self, staff_id, temporary_password, expires_at=None):
        self.staff_id = staff_id
        self._temporary_password = temporary_password
        self.expires_at = expires_at

    def __repr__(self):
        return f"CreatedStaffAccount(staff_id={self.staff_id!r})"

    @sensitive_variables("password")
    def take_temporary_password(self):
        password = self._temporary_password
        self._temporary_password = None
        return password


def _mutation(operation):
    @wraps(operation)
    @sensitive_variables()
    def run(*args, **kwargs):
        try:
            connection = connections[DEFAULT_DB_ALIAS]
            # The caller may hand off a credential immediately after this service returns.
            if connection.in_atomic_block or not connection.get_autocommit():
                raise StaffAdminUnavailable(_UNAVAILABLE)
            with transaction.atomic(using=DEFAULT_DB_ALIAS, durable=True):
                return operation(*args, **kwargs)
        except (Error, ImproperlyConfigured):
            pass
        # Raise outside the handler to discard the driver error from the exception context.
        raise StaffAdminUnavailable(_UNAVAILABLE)

    return run


def _valid_staff_id(value):
    return type(value) is int and 0 < value <= 2_147_483_647


def _locked_staff():
    return StaffUser.objects.using(DEFAULT_DB_ALIAS).select_for_update().only(
        "username", "role_code", "is_active"
    )


def require_staff_admin(request, *, lock=False):
    user = getattr(request, "user", None)
    if (
        isinstance(user, StaffUser)
        and user.is_authenticated
        and user.is_active
        and user.role_code == Role.SYSTEM_ADMIN
        and _valid_staff_id(user.pk)
        and not user._state.adding
    ):
        # Mutations hold a write lock on the actor until their audit commits.
        staff = _locked_staff() if lock else StaffUser.objects.using(DEFAULT_DB_ALIAS).only("role_code", "is_active")
        actor = staff.filter(pk=user.pk).first()
        if actor is not None and actor.is_active and actor.role_code == Role.SYSTEM_ADMIN:
            return actor.pk
    raise StaffAdminDenied("Only an active System Admin can administer staff accounts.")


def _target(target_id):
    if _valid_staff_id(target_id):
        target = _locked_staff().filter(pk=target_id).first()
        if target is not None:
            return target
    raise StaffAccountNotFound("Staff account was not found.")


def _audit(request, actor_id, event, object_type, target_id):
    # The web audit procedure participates in the caller's transaction and returns no rows.
    with connections[DEFAULT_DB_ALIAS].cursor() as cursor:
        cursor.execute(
            "EXEC audit.usp_LogSecurityEvent @EventType=%s, @Outcome=%s, "
            "@StaffUserId=%s, @ObjectType=%s, @ObjectId=%s, @ClientIp=%s;",
            (event, "Success", actor_id, object_type, target_id, client_ip(request)),
        )
        while True:
            if cursor.description:
                cursor.fetchall()
            if not cursor.nextset():
                break


@sensitive_variables()
def _new_account(username, role_code, first_name, last_name, credentials):
    if not isinstance(role_code, str) or role_code not in Role.values:
        raise StaffAdminInvalid("Choose one valid staff role.")
    if not all(isinstance(value, str) for value in (username, first_name, last_name)):
        raise StaffAdminInvalid("Enter valid staff account details.")
    if credentials is not None and (
        not isinstance(credentials, str) or (credentials and not credentials.isascii())
    ):
        raise StaffAdminInvalid("Enter valid staff credentials.")

    # Match the existing lockout key without truncating a submitted username.
    username = StaffUser.normalize_username(username.strip()).casefold()
    account = StaffUser(
        username=username,
        role_code=role_code,
        first_name=first_name,
        last_name=last_name,
        credentials=credentials or None,
        must_change_password=True,
    )
    try:
        # SQL Server nvarchar(150) measures UTF-16 code units.
        if any(len(value.encode("utf-16-le")) > 300 for value in (username, first_name, last_name)):
            raise StaffAdminInvalid("Enter valid staff account details.")
        account.clean_fields(exclude={"password"})
    except (UnicodeEncodeError, ValidationError):
        pass
    else:
        return account
    raise StaffAdminInvalid("Enter valid staff account details.")


@_mutation
@sensitive_variables()
def create_staff_account(request, *, username, role_code, first_name="", last_name="", credentials=None):
    """Create a staff account and return its handoff after the audit commits."""
    actor_id = require_staff_admin(request, lock=True)
    account = _new_account(username, role_code, first_name, last_name, credentials)
    if StaffUser.objects.using(DEFAULT_DB_ALIAS).filter(username__iexact=account.username).exists():
        raise StaffAdminInvalid("That username is already in use.")
    temporary_password = token_urlsafe(24)
    account.password = make_password(temporary_password)
    # The unique constraint also protects the write if two admins race.
    account.save(using=DEFAULT_DB_ALIAS, force_insert=True)
    _audit(request, actor_id, "AccountCreated", "StaffUser", account.pk)
    return CreatedStaffAccount(account.pk, temporary_password)


@_mutation
def disable_staff_account(request, *, target_id):
    """Disable an account, returning whether its state changed."""
    actor_id = require_staff_admin(request, lock=True)
    target = _target(target_id)
    if not target.is_active:
        return False
    target.is_active = False
    target.disabled_at = timezone.now()
    target.disabled_by_id = actor_id
    target.save(using=DEFAULT_DB_ALIAS, update_fields=["is_active", "disabled_at", "disabled_by"])
    _audit(request, actor_id, "AccountDisabled", "StaffUser", target.pk)
    return True


@_mutation
def unlock_staff_account(request, *, target_id):
    """Clear the account's Axes password attempts, returning whether any existed."""
    actor_id = require_staff_admin(request, lock=True)
    target = _target(target_id)
    # Axes interprets a blank username as an unfiltered reset.
    if not target.username:
        return False
    # Axes uses the same default database for the rolling window and legacy attempts.
    if not AxesProxyHandler.reset_attempts(username=target.username):
        return False
    _audit(request, actor_id, "AccountChanged", "StaffUnlock", target.pk)
    return True


def _resettable(actor_id, target_id, *, lock):
    """The target of a reset: an active account other than the administrator's own."""
    accounts = StaffUser.objects.using(DEFAULT_DB_ALIAS)
    if lock:
        accounts = accounts.select_for_update()
    target = accounts.only("username", "password", "is_active").filter(pk=target_id).first() \
        if _valid_staff_id(target_id) else None
    if target is None:
        raise StaffAccountNotFound("Staff account was not found.")
    if target.pk == actor_id:
        raise StaffAdminInvalid("Use Change password to change your own password.")
    if not target.is_active:
        raise StaffAdminInvalid("This account is disabled, so its password can't be reset.")
    return target


RESET_CONFIRMATION_MINUTES = 10


@sensitive_variables()
def open_reset_confirmation(request, *, target_id):
    """Start a confirmation for one active, other account and return its nonce for the page's form.

    Opening again for the same account replaces the nonce, so only the newest page can be submitted.
    Confirmations for other accounts are untouched.
    """
    actor_id = require_staff_admin(request)
    try:
        target = _resettable(actor_id, target_id, lock=False)
        nonce = token_urlsafe(18)
        StaffResetConfirmation.objects.using(DEFAULT_DB_ALIAS).update_or_create(
            admin_id=actor_id, target_id=target.pk,
            defaults={"nonce": nonce, "fingerprint": password_fingerprint(target.password), "issued_at": credential_now()},
        )
    except (Error, ImproperlyConfigured):
        pass
    else:
        return nonce
    raise StaffAdminUnavailable(_UNAVAILABLE)


@_mutation
@sensitive_variables()
def reset_staff_password(request, *, target_id, confirmation):
    """Replace an account's password with a one-time temporary one, returning the handoff after the audit commits.

    `confirmation` is the nonce from open_reset_confirmation. It is spent in the same transaction as the reset.

    The new hash, the first-change flag and the PasswordReset event commit together. An account without an
    authenticator also gets `last_login` cleared, so the one-use rule for a temporary password applies again.
    """
    actor_id = require_staff_admin(request, lock=True)
    target = _resettable(actor_id, target_id, lock=True)
    # The confirmation is read and spent under the target's row lock, in this transaction. A nonce that doesn't
    # match changes nothing, so an older page can't spend a newer confirmation for this or any other account.
    row = StaffResetConfirmation.objects.using(DEFAULT_DB_ALIAS).select_for_update().filter(
        admin_id=actor_id, target_id=target.pk,
    ).first()
    if (
        row is None or not isinstance(confirmation, str) or not constant_time_compare(row.nonce, confirmation)
        or credential_now() - row.issued_at >= timedelta(minutes=RESET_CONFIRMATION_MINUTES)
    ):
        raise StaffAdminConflict("That confirmation is out of date or was already used.")
    if row.fingerprint != password_fingerprint(target.password):
        raise StaffAdminConflict("The account changed after you confirmed.")
    row.delete()
    temporary_password = readable_password()
    target.password = make_password(temporary_password)
    target.must_change_password = True
    # The 24-hour clock starts when the hash is stored, and ends the password at every sign-in step.
    target.temporary_password_issued_at = credential_now()
    fields = ["password", "must_change_password", "temporary_password_issued_at"]
    if not Authenticator.objects.using(DEFAULT_DB_ALIAS).filter(
        user_id=target.pk, type=Authenticator.Type.TOTP
    ).exists():
        target.last_login = None
        fields.append("last_login")
    target.save(using=DEFAULT_DB_ALIAS, update_fields=fields)
    _audit(request, actor_id, "PasswordReset", "StaffUser", target.pk)
    return CreatedStaffAccount(target.pk, temporary_password, temporary_password_expires_at(target))
