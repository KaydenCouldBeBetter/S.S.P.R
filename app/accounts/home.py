"""Issue #9: send each staff role to a page it is allowed to use after sign-in.

Why a map? Practice Manager and System Admin cannot use patient search, and a GET there is an audited
denial, so sending every role to search made the first page after sign-in an AccessDenied event.
Enke might ask why the redirect carries no query string: a patient search term or other PHI must
never travel in a URL, so the target is always a reversed route name.
"""

from django.urls import NoReverseMatch, reverse

from .models import Role

# Ordered by preference. The first route that exists wins, so a role can name a page that
# arrives later (reports) and fall back to a page it can already use.
_HOME_ROUTES = {
    Role.FRONT_DESK: ("patients:search",),
    Role.MEDICAL_ASSISTANT: ("patients:search",),
    Role.NURSE: ("patients:search",),
    Role.PROVIDER: ("patients:search",),
    Role.BILLING: ("reports:index", "patients:search"),
    Role.PRACTICE_MANAGER: ("reports:index",),
    Role.SYSTEM_ADMIN: ("staff_admin_accounts",),
}


def home_url(role_code):
    """Return the landing URL for a role, or None when the role has no workspace page yet."""
    for route in _HOME_ROUTES.get(role_code, ()):
        try:
            return reverse(route)
        except NoReverseMatch:
            continue
    return None
