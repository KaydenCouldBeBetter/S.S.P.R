from django.urls import include, path
from django.shortcuts import redirect

from accounts.models import Role

def staff_home(request):
    if request.user.is_authenticated and request.user.role_code == Role.SYSTEM_ADMIN:
        return redirect("staff_admin_accounts")
    if request.user.is_authenticated and request.user.role_code in (Role.BILLING, Role.PRACTICE_MANAGER):
        return redirect("reports:index")
    return redirect("patients:search")


urlpatterns = [
    path("", staff_home, name="staff_home"),
    path("accounts/", include("accounts.urls")),
    path("patients/", include("patients.urls")),
    path("reports/", include("reports.urls")),
]
