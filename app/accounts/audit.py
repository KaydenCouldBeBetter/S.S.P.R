"""Record authentication events through the web user's limited audit procedure."""
import re
from ipaddress import ip_address
from logging import getLogger
from unicodedata import normalize

from allauth.mfa import signals as mfa_signals
from axes.signals import user_locked_out
from django.contrib.auth.signals import user_login_failed
from django.db import Error as DjangoDatabaseError
from django.db import connections
from django.dispatch import receiver
from django.http import HttpResponse
from django.utils.deprecation import MiddlewareMixin

SESSION_TOTP_ID = "staff_verified_totp_id"
SESSION_STARTED_AT = "staff_session_started_at"   # epoch seconds when TOTP was verified
SESSION_LAST_ACTIVE = "staff_last_active_at"       # epoch seconds of last non-lock request
SESSION_LOCKED_AT = "staff_locked_at"             # epoch seconds of a manual lock (Lock button or "Lock now")
logger = getLogger(__name__)


class AuthAuditUnavailable(Exception):
    """The required audit write failed."""


def _unavailable_response():
    return HttpResponse("Authentication is temporarily unavailable.", status=503)


class AuthAuditMiddleware(MiddlewareMixin):
    def process_exception(self, request, exception):
        if isinstance(exception, AuthAuditUnavailable):
            return _unavailable_response()

    def process_response(self, request, response):
        if getattr(request, "auth_audit_unavailable", False) and response.status_code != 429:
            return _unavailable_response()
        return response


def client_ip(request):
    # Only trust the peer address. A deployed proxy needs an explicit trust configuration.
    try:
        return str(ip_address(request.META.get("REMOTE_ADDR")))
    except ValueError:
        return None


def normalize_attempted_username(username):
    return normalize("NFKC", username).casefold()[:150] if username else None


# Staff usernames use Django's username characters (accounts/forms.py, UnicodeUsernameValidator).
_USERNAME_SHAPE = re.compile(r"[\w.@+-]+\Z")
NOT_A_USERNAME = "(not a username)"


def audit_username(name):
    """What the audit log keeps of a typed sign-in name.

    A name shaped like a staff username is kept, so failed sign-ins can be traced to an account. Anything else,
    such as a full name typed into the wrong box, becomes a fixed label: the audit log is append-only and must
    never hold patient data.
    """
    if name is None:
        return None
    return name if _USERNAME_SHAPE.match(name) else NOT_A_USERNAME


def attempted_username(request, credentials=None):
    supplied = (credentials or {}).get("username") or request.POST.get("login")
    return normalize_attempted_username(supplied)


def record_security_event(
    request, event, outcome, *, user=None, username=None, object_type=None, object_id=None
):
    with connections["default"].cursor() as cursor:
        cursor.execute(
            "EXEC audit.usp_LogSecurityEvent @EventType=%s, @Outcome=%s, "
            "@StaffUserId=%s, @Username=%s, @ObjectType=%s, @ObjectId=%s, @ClientIp=%s",
            [event, outcome, user.pk if user else None, audit_username(username), object_type, object_id,
             client_ip(request)],
        )


def require_security_event(request, event, outcome, **details):
    try:
        record_security_event(request, event, outcome, **details)
    except DjangoDatabaseError:
        logger.error("Authentication audit write failed for %s", event)
        raise AuthAuditUnavailable from None


def _record_axes_event(request, event, outcome, username):
    try:
        require_security_event(request, event, outcome, username=username)
    except AuthAuditUnavailable:
        # A signal error would stop dispatch before Axes can count or report the failure.
        request.auth_audit_unavailable = True


@receiver(user_login_failed)
def record_password_failure(sender, request, credentials, **kwargs):
    if request is not None:
        _record_axes_event(
            request, "SignInFailed", "Failure", username=attempted_username(request, credentials)
        )


@receiver(user_locked_out)
def record_lockout(sender, request, username, **kwargs):
    _record_axes_event(request, "Lockout", "Denied", username)


@receiver(mfa_signals.authentication_failed)
def record_mfa_failure(sender, request, user, reauthentication=False, **kwargs):
    if not reauthentication:
        require_security_event(request, "SignInFailed", "Failure", user=user)
