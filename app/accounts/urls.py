from django.urls import include, path

from . import staff_admin_views
from .views import AuditedActivateTOTPView, AuditedAuthenticateView, AuditedPasswordChangeView, SessionLockView

urlpatterns = [
    path("staff/", staff_admin_views.staff_admin_accounts, name="staff_admin_accounts"),
    path("staff/create/", staff_admin_views.staff_admin_create, name="staff_admin_create"),
    path("staff/<int:staff_id>/", staff_admin_views.staff_admin_detail, name="staff_admin_detail"),
    path("staff/<int:staff_id>/disable/", staff_admin_views.staff_admin_action,
         {"action": "disable"}, name="staff_admin_disable"),
    path("staff/<int:staff_id>/unlock/", staff_admin_views.staff_admin_action,
         {"action": "unlock"}, name="staff_admin_unlock"),
    path("2fa/totp/activate/", AuditedActivateTOTPView.as_view(), name="mfa_activate_totp"),
    path("2fa/authenticate/", AuditedAuthenticateView.as_view(), name="mfa_authenticate"),
    path("password/change/", AuditedPasswordChangeView.as_view(), name="account_change_password"),
    path("lock/", SessionLockView.as_view(), name="session_lock"),
    path("", include("allauth.urls")),
]
