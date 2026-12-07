"""Keep a session that still needs a password change or MFA enrollment within that flow."""
from django.contrib.auth import SESSION_KEY, logout
from django.shortcuts import redirect
from django.utils.cache import add_never_cache_headers
from django.utils.deprecation import MiddlewareMixin

from .adapter import enrolled_totp_id
from .audit import SESSION_TOTP_ID

ENROLLMENT_VIEWS = {"mfa_activate_totp", "account_reauthenticate", "account_logout"}
PASSWORD_CHANGE_VIEW = "account_change_password"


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
        if request.user.must_change_password:
            # A temporary password is replaced first. An enrolled account has already passed MFA.
            return None if view_name == PASSWORD_CHANGE_VIEW else redirect(PASSWORD_CHANGE_VIEW)
        if totp_id is not None or view_name in ENROLLMENT_VIEWS:
            return None
        return redirect("mfa_activate_totp")

    def process_response(self, request, response):
        if request.user.is_authenticated:
            add_never_cache_headers(response)
        return response
