from django.urls import include, path
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache

from accounts.home import home_url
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


urlpatterns = [
    path("", staff_home, name="staff_home"),
    path("accounts/", include("accounts.urls")),
    path("patients/", include("patients.urls")),
    path("reports/", include("reports.urls")),
    path("settings/", practice_settings_page, name="practice_settings"),
]
