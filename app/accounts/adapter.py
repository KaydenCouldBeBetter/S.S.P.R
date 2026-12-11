import time

from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.internal.flows.login import get_authentication_records
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.core.internal import ratelimit
from allauth.mfa.adapter import DefaultMFAAdapter
from allauth.mfa.models import Authenticator
from django.db import transaction
from django.shortcuts import redirect
from django.utils.crypto import constant_time_compare

from .credentials import password_fingerprint, temporary_password_expired
from .audit import SESSION_LAST_ACTIVE, SESSION_STARTED_AT, SESSION_TOTP_ID, record_security_event, require_security_event
from .encryption import decrypt_mfa_secret, encrypt_mfa_secret
from .models import StaffUser


# The credential a sign-in verified, kept until the sign-in completes (US-05).
SESSION_VERIFIED_PASSWORD = "staff_verified_password"


def credential_is_current(session, current, *, consume):
    """The password this sign-in verified is still the account's password, and a reset one hasn't expired.

    `consume` removes the record, which the final check does. The check before an authenticator code is
    validated only looks, so it can refuse without spending anything.
    """
    verified = session.pop(SESSION_VERIFIED_PASSWORD, None) if consume else session.get(SESSION_VERIFIED_PASSWORD)
    return (
        isinstance(verified, dict) and verified.get("user_id") == current.pk
        and isinstance(verified.get("fingerprint"), str)
        and constant_time_compare(verified["fingerprint"], password_fingerprint(current.password))
        and not temporary_password_expired(current)
    )


def enrolled_totp_id(user):
    return Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).values_list(
        "pk", flat=True
    ).first()


class AccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        """Accounts are created only by the System Admin (US-01)."""
        return False

    def pre_authenticate(self, request, **credentials):
        # allauth 65.23.0 DefaultAccountAdapter.authenticate rolls this back on success.
        # Only the password path uses this action. MFA keeps login_failed.
        self._login_failed_rl_usage = ratelimit.consume(
            request, app="allauth.account", action="password_login_failed"
        )
        if not self._login_failed_rl_usage:
            raise self.validation_error("too_many_login_attempts")

    def authenticate(self, request, **credentials):
        user = super().authenticate(request, **credentials)
        if user is not None and request is not None and hasattr(request, "session"):
            # A pending sign-in (password done, authenticator code to come) is tied to this exact credential.
            request.session[SESSION_VERIFIED_PASSWORD] = {
                "user_id": user.pk, "fingerprint": password_fingerprint(user.password),
            }
        return user

    def _may_sign_in(self, request, user, current, totp_id):
        """The final check, made under the account's row lock, so nothing can change before the session exists."""
        if not current.is_active or not credential_is_current(request.session, current, consume=True):
            return False
        if current.must_change_password and totp_id is None:
            # New accounts have no last_login until Django's first successful sign-in.
            return current.last_login is None and current.password == user.password
        return True

    def login(self, request, user):
        if not user.is_active:
            require_security_event(request, "SignInFailed", "Denied", user=user)
            raise ImmediateHttpResponse(self.respond_user_inactive(request, user))

        totp_id = enrolled_totp_id(user)
        if totp_id is not None:
            verified = any(
                record["method"] == "mfa" for record in get_authentication_records(request, user)
            )
            if not verified:
                # Enrollment may have completed in a separate browser during sign-in.
                raise ImmediateHttpResponse(redirect("account_login"))

        with transaction.atomic():
            # Read the account again, locked: an admin reset, a password change or the 24-hour deadline after
            # the password step must end this sign-in, and the SignIn row and session follow in the same step.
            current = StaffUser.objects.select_for_update().get(pk=user.pk)
            if self._may_sign_in(request, user, current, totp_id):
                self._finish_login(request, user, totp_id)
                return
        require_security_event(request, "SignInFailed", "Denied", user=current)
        raise ImmediateHttpResponse(redirect("account_login"))

    def _finish_login(self, request, user, totp_id):
        require_security_event(request, "SignIn", "Success", user=user)
        super().login(request, user)
        request.session[SESSION_TOTP_ID] = totp_id
        now = time.time()
        request.session[SESSION_STARTED_AT] = now
        request.session[SESSION_LAST_ACTIVE] = now

    def get_login_redirect_url(self, request):
        if request.user.must_change_password:
            return redirect("account_change_password").url
        if not request.session.get(SESSION_TOTP_ID):
            return redirect("mfa_activate_totp").url
        return super().get_login_redirect_url(request)

    def logout(self, request):
        user = request.user
        super().logout(request)
        if user.is_authenticated:
            record_security_event(request, "SignOut", "Success", user=user)


class StaffMFAAdapter(DefaultMFAAdapter):
    def encrypt(self, text):
        return encrypt_mfa_secret(text)

    def decrypt(self, encrypted_text):
        return decrypt_mfa_secret(encrypted_text)

    def can_delete_authenticator(self, authenticator):
        # Staff can use recovery codes. Replacing a lost authenticator needs a reset policy.
        return False
