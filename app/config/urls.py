from django.urls import include, path
from django.shortcuts import redirect

from accounts.models import Role
from accounts.practice_settings_views import practice_settings_page

def staff_home(request):
    if request.user.is_authenticated and request.user.role_code == Role.SYSTEM_ADMIN:
        return redirect("staff_admin_accounts")
    return redirect("patients:search")


urlpatterns = [
    path("", staff_home, name="staff_home"),
    path("accounts/", include("accounts.urls")),
    path("patients/", include("patients.urls")),
    path("settings/", practice_settings_page, name="practice_settings"),
]
