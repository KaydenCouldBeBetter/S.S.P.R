"""Gate staff requests on MFA, enrollment and session deadlines."""
import time
from math import isfinite
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model, logout
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.utils.deprecation import MiddlewareMixin

from . import audit
from .adapter import enrolled_totp_id
from .audit import SESSION_LAST_ACTIVE, SESSION_LOCKED_AT, SESSION_STARTED_AT, SESSION_TOTP_ID

ENROLLMENT_VIEWS = {"mfa_activate_totp", "account_reauthenticate"}
PASSWORD_CHANGE_VIEW = "account_change_password"
SESSION_LOCK_VIEW = "session_lock"
KEEPALIVE_VIEW = "session_keepalive"
# Pages with no patient or account data that must stay reachable while locked or mid-setup (spec 08 §3.6).
ALWAYS_OPEN_VIEWS = {"help"}


def _valid_timestamp(value, now):
    return type(value) in (int, float) and isfinite(value) and 0 < value <= now


def session_is_locked(request):
    """True when this signed-in session is behind the lock screen (idle on the server, or locked by hand)."""
    session = request.session
    last_active = session.get(SESSION_LAST_ACTIVE)
    if session.get(SESSION_LOCKED_AT):
        return True
    return not _valid_timestamp(last_active, time.time()) or time.time() - last_active >= settings.STAFF_IDLE_LOCK_SECONDS



def forced_sign_out(request, reason, user=None):
    """End the session for the server's own reasons, recorded like any sign-out (no patient data).

    The session ends first and the audit row follows, so a slow or failing audit write can't keep the
    session open. If the row can't be written, the failure is logged; the session has ended either way.
    """
    user = request.user if user is None else user
    logout(request)
    _audit_sign_out(request, user, reason)


def _audit_sign_out(request, user, reason):
    try:
        audit.require_security_event(request, "SignOut", "Success", user=user, object_type=reason)
    except audit.AuthAuditUnavailable:
        pass   # require_security_event already logged it


class StaffMfaMiddleware(MiddlewareMixin):
    def process_view(self, request, view_func, view_args, view_kwargs):
        if not request.user.is_authenticated:
            if SESSION_KEY in request.session:
                # Disabled accounts must not regain this session if reactivated later.
                user_id = request.session.get(SESSION_KEY)
                request.session.flush()
                user = get_user_model()._default_manager.filter(pk=user_id).first()
                if user is not None:
                    _audit_sign_out(request, user, "AccountDisabled")
            return None

        view_name = request.resolver_match.view_name
        if view_name == "account_logout" or view_name in ALWAYS_OPEN_VIEWS:
            return None

        totp_id = enrolled_totp_id(request.user)
        if request.session.get(SESSION_TOTP_ID) != totp_id:
            # A different session changed enrollment. Start a fresh sign-in.
            forced_sign_out(request, "EnrollmentChanged")
            return redirect("account_login")

        now = time.time()
        started = request.session.get(SESSION_STARTED_AT)
        last_active = request.session.get(SESSION_LAST_ACTIVE)
        if (not _valid_timestamp(started, now) or not _valid_timestamp(last_active, now)
                or now - started >= settings.STAFF_SESSION_MAX_SECONDS):
            forced_sign_out(request, "SessionLimit")
            return redirect("account_login")

        # Locked by idle time on the server, or by the Lock button (spec 08 §9.1).
        idle_locked = now - last_active >= settings.STAFF_IDLE_LOCK_SECONDS or bool(request.session.get(SESSION_LOCKED_AT))
        if idle_locked:
            if totp_id is None:
                # Password-only sessions cannot unlock. Restart enrollment or first sign-in.
                forced_sign_out(request, "IdleWithoutMfa")
                return redirect("account_login")
            if view_name == SESSION_LOCK_VIEW:
                return None
            return redirect(f"{reverse(SESSION_LOCK_VIEW)}?{urlencode({'next': request.path})}")

        if view_name == SESSION_LOCK_VIEW:
            # An unlocked session may only POST "lock" here; anything else has nothing to unlock.
            if request.method == "POST" and request.POST.get("action") == "lock":
                return None
            return redirect("staff_home")
        # Every other request counts as activity, including the keepalive that "Stay signed in" sends.
        request.session[SESSION_LAST_ACTIVE] = now
        if view_name == KEEPALIVE_VIEW:
            # "Stay signed in" on the password change or authenticator setup page: extend the session
            # there rather than redirect, which the idle script would read as "locked".
            return None
        if request.user.must_change_password:
            return None if view_name == PASSWORD_CHANGE_VIEW else redirect(PASSWORD_CHANGE_VIEW)
        if totp_id is not None or view_name in ENROLLMENT_VIEWS:
            return None
        return redirect("mfa_activate_totp")

    def process_response(self, request, response):
        if request.user.is_authenticated or getattr(request.resolver_match, "view_name", None) == SESSION_LOCK_VIEW:
            add_never_cache_headers(response)
        return response
