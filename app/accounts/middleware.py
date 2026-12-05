"""Keep a password-only session within the allauth enrollment flow."""
from django.contrib.auth import SESSION_KEY, logout
from django.shortcuts import redirect
from django.utils.cache import add_never_cache_headers
from django.utils.deprecation import MiddlewareMixin

from .adapter import enrolled_totp_id
from .audit import SESSION_TOTP_ID

ENROLLMENT_VIEWS = {"mfa_activate_totp", "account_reauthenticate", "account_logout"}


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
        if totp_id is not None and request.session.get(SESSION_TOTP_ID) == totp_id:
            return None
        if totp_id is None and view_name in ENROLLMENT_VIEWS:
            return None
        if totp_id is None and request.session.get(SESSION_TOTP_ID) is None:
            return redirect("mfa_activate_totp")

        # An authenticator was added or replaced in a different session.
        logout(request)
        return redirect("account_login")

    def process_response(self, request, response):
        if request.user.is_authenticated:
            add_never_cache_headers(response)
        return response
