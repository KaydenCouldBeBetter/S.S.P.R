"""Gate staff requests on MFA, enrollment and session deadlines."""
import time
from math import isfinite
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import SESSION_KEY, logout
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.utils.deprecation import MiddlewareMixin

from .adapter import enrolled_totp_id
from .audit import SESSION_LAST_ACTIVE, SESSION_STARTED_AT, SESSION_TOTP_ID

ENROLLMENT_VIEWS = {"mfa_activate_totp", "account_reauthenticate"}
PASSWORD_CHANGE_VIEW = "account_change_password"
SESSION_LOCK_VIEW = "session_lock"


def _valid_timestamp(value, now):
    return type(value) in (int, float) and isfinite(value) and 0 < value <= now


class StaffMfaMiddleware(MiddlewareMixin):
    def process_view(self, request, view_func, view_args, view_kwargs):
        if not request.user.is_authenticated:
            if SESSION_KEY in request.session:
                # Disabled accounts must not regain this session if reactivated later.
                request.session.flush()
            return None

        view_name = request.resolver_match.view_name
        if view_name == "account_logout":
            return None

        totp_id = enrolled_totp_id(request.user)
        if request.session.get(SESSION_TOTP_ID) != totp_id:
            # A different session changed enrollment. Start a fresh sign-in.
            logout(request)
            return redirect("account_login")

        now = time.time()
        started = request.session.get(SESSION_STARTED_AT)
        last_active = request.session.get(SESSION_LAST_ACTIVE)
        if (not _valid_timestamp(started, now) or not _valid_timestamp(last_active, now)
                or now - started >= settings.STAFF_SESSION_MAX_SECONDS):
            logout(request)
            return redirect("account_login")

        idle_locked = now - last_active >= settings.STAFF_IDLE_LOCK_SECONDS
        if idle_locked:
            if totp_id is None:
                # Password-only sessions cannot unlock. Restart enrollment or first sign-in.
                logout(request)
                return redirect("account_login")
            if view_name == SESSION_LOCK_VIEW:
                return None
            return redirect(f"{reverse(SESSION_LOCK_VIEW)}?{urlencode({'next': request.path})}")

        if view_name == SESSION_LOCK_VIEW:
            return redirect("staff_home")
        request.session[SESSION_LAST_ACTIVE] = now
        if request.user.must_change_password:
            return None if view_name == PASSWORD_CHANGE_VIEW else redirect(PASSWORD_CHANGE_VIEW)
        if totp_id is not None or view_name in ENROLLMENT_VIEWS:
            return None
        return redirect("mfa_activate_totp")

    def process_response(self, request, response):
        if request.user.is_authenticated or getattr(request.resolver_match, "view_name", None) == SESSION_LOCK_VIEW:
            add_never_cache_headers(response)
        return response
