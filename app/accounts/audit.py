"""Record authentication events through the web user's limited audit procedure."""
from ipaddress import ip_address
from unicodedata import normalize

from allauth.mfa import signals as mfa_signals
from allauth.mfa.models import Authenticator
from axes.signals import user_locked_out
from django.contrib.auth.signals import user_login_failed
from django.db import connections
from django.dispatch import receiver

SESSION_TOTP_ID = "staff_verified_totp_id"


def client_ip(request):
    # Only trust the peer address. A deployed proxy needs an explicit trust configuration.
    try:
        return str(ip_address(request.META.get("REMOTE_ADDR")))
    except ValueError:
        return None


def attempted_username(request, credentials=None):
    supplied = (credentials or {}).get("username") or request.POST.get("login")
    return normalize("NFKC", supplied).casefold()[:150] if supplied else None


def record_security_event(request, event, outcome, *, user=None, username=None):
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "EXEC audit.usp_LogSecurityEvent @EventType=%s, @Outcome=%s, "
            "@StaffUserId=%s, @Username=%s, @ClientIp=%s",
            [event, outcome, user.pk if user else None, username, client_ip(request)],
        )


@receiver(user_login_failed)
def record_password_failure(sender, request, credentials, **kwargs):
    if request is not None:
        record_security_event(
            request, "SignInFailed", "Failure", username=attempted_username(request, credentials)
        )


@receiver(user_locked_out)
def record_lockout(sender, request, username, **kwargs):
    record_security_event(request, "Lockout", "Denied", username=username)


@receiver(mfa_signals.authentication_failed)
def record_mfa_failure(sender, request, user, reauthentication=False, **kwargs):
    if not reauthentication:
        record_security_event(request, "SignInFailed", "Failure", user=user)


@receiver(mfa_signals.authenticator_added)
def record_enrollment(sender, request, user, authenticator, **kwargs):
    if authenticator.type == Authenticator.Type.TOTP:
        record_security_event(request, "MfaEnrolled", "Success", user=user)
        request.session[SESSION_TOTP_ID] = authenticator.pk
