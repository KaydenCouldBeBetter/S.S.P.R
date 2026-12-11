from django.conf import settings
from django.urls import include, path
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache

from accounts.home import home_url
from accounts.middleware import session_is_locked
from accounts.practice_settings_views import practice_settings_page


@never_cache
def staff_home(request):
    if not request.user.is_authenticated:
        # Search sends an anonymous visitor to sign-in and back; keep that route.
        return redirect("patients:search")
    target = home_url(request.user.role_code)
    if target is None:
        return render(request, "accounts/staff_home.html")
    return redirect(target)


def help_page(request):
    """One static help page: roles, the idle lock, emergency access and who to contact (spec 08 §3.6).

    Open to everyone, including a locked or signed-out screen: it holds no patient or account data.
    """
    user = request.user
    brand_only = not user.is_authenticated or user.must_change_password or session_is_locked(request)
    return render(request, "staff/help.html", {
        "brand_only": brand_only,
        "idle_minutes": settings.STAFF_IDLE_LOCK_SECONDS // 60,
        "session_hours": settings.STAFF_SESSION_MAX_SECONDS // 3600,
    })


handler403 = "accounts.error_pages.handler403"

urlpatterns = [
    path("", staff_home, name="staff_home"),
    path("help/", help_page, name="help"),
    path("accounts/", include("accounts.urls")),
    path("patients/", include("patients.urls")),
    path("reports/", include("reports.urls")),
    path("settings/", practice_settings_page, name="practice_settings"),
]
