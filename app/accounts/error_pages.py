"""Access denied inside the normal shell (spec 08 §9.7), so a refused user is never stranded.

The views refuse with a short plain-text 403 (and write their AccessDenied audit row first). This
middleware turns that response into the shell page for a signed-in browser. It keeps the view's own
sentence, which is always a fixed string, and never echoes the URL, the patient or the record asked for.
Enke might ask why not raise PermissionDenied everywhere: each view already audits and words its refusal,
and changing that contract in ten modules would touch the audited paths for a purely visual change.
"""

import secrets
from logging import getLogger

from django.shortcuts import render
from django.urls import reverse
from django.utils.deprecation import MiddlewareMixin

from .home import home_url
from .models import Role

logger = getLogger(__name__)

_HOME_LABELS = {
    "patients:today": "Back to Today",
    "patients:search": "Back to patient search",
    "reports:index": "Back to reports",
    "staff_admin_accounts": "Back to accounts",
}
_EMERGENCY_ROLES = {Role.NURSE, Role.MEDICAL_ASSISTANT}


def _home(user):
    url = home_url(user.role_code) or reverse("staff_home")
    for route, label in _HOME_LABELS.items():
        try:
            if reverse(route) == url:
                return url, label
        except Exception:  # noqa: BLE001 - a missing route just means no matching label
            continue
    return url, "Back to home"


_CHART_VIEWS = {"patients:open_chart", "patients:chart_summary", "patients:chart_section"}


def access_denied(request, reason="", status=403):
    user = request.user
    reference = f"403-{secrets.token_hex(2).upper()}"
    match = getattr(request, "resolver_match", None)
    view_name = match.view_name if match else ""
    # The reference lets support find the audit row by time and role; no URL, patient or record is logged.
    logger.info("Access denied page %s for role %s at view %s", reference, user.role_code, view_name)
    home, home_label = _home(user)
    # Only a refused chart read can be helped by emergency access; check-in, registration and the rest can't.
    offer_emergency = user.role_code in _EMERGENCY_ROLES and view_name in _CHART_VIEWS
    return render(request, "staff/403.html", {
        "reason": reason, "reference": reference, "home": home, "home_label": home_label,
        "offer_emergency": offer_emergency,
        # After a lock, go home rather than back to the refused page; this page never echoes its URL.
        "lock_next": home,
    }, status=status)


class AccessDeniedPageMiddleware(MiddlewareMixin):
    """Render a signed-in user's plain-text 403 as the shell's Access denied page."""

    def process_response(self, request, response):
        if (
            response.status_code == 403
            and response.get("Content-Type", "").startswith("text/plain")
            and getattr(getattr(request, "user", None), "is_authenticated", False)
        ):
            reason = response.content.decode("utf-8", "replace").strip()[:200]
            page = access_denied(request, reason)
            # Keep the refusing view's own headers (never_cache, Vary, cookies); only the body changes.
            for header, value in response.items():
                if header.lower() not in ("content-type", "content-length"):
                    page[header] = value
            page.cookies = response.cookies
            return page
        return response


def handler403(request, exception=None):
    if getattr(request.user, "is_authenticated", False):
        return access_denied(request)
    return render(request, "staff/403.html", {"reference": f"403-{secrets.token_hex(2).upper()}"}, status=403)
