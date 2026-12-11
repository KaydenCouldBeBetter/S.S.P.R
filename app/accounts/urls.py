from django.http import HttpResponseNotFound
from django.urls import include, path, re_path

from . import staff_admin_views
from .views import (
    AuditedActivateTOTPView, AuditedAuthenticateView, AuditedPasswordChangeView, SessionLockView, session_keepalive,
)

urlpatterns = [
    path("staff/", staff_admin_views.staff_admin_accounts, name="staff_admin_accounts"),
    path("staff/create/", staff_admin_views.staff_admin_create, name="staff_admin_create"),
    path("staff/<int:staff_id>/", staff_admin_views.staff_admin_detail, name="staff_admin_detail"),
    path("staff/<int:staff_id>/disable/", staff_admin_views.staff_admin_action,
         {"action": "disable"}, name="staff_admin_disable"),
    path("staff/<int:staff_id>/unlock/", staff_admin_views.staff_admin_action,
         {"action": "unlock"}, name="staff_admin_unlock"),
    path("staff/<int:staff_id>/reset-password/", staff_admin_views.staff_admin_reset_password,
         name="staff_admin_reset_password"),
    path("2fa/totp/activate/", AuditedActivateTOTPView.as_view(), name="mfa_activate_totp"),
    path("2fa/authenticate/", AuditedAuthenticateView.as_view(), name="mfa_authenticate"),
    path("password/change/", AuditedPasswordChangeView.as_view(), name="account_change_password"),
    path("lock/", SessionLockView.as_view(), name="session_lock"),
    path("session/keepalive/", session_keepalive, name="session_keepalive"),
    # Staff accounts have no email address (D5), so email pages and emailed reset are closed.
    re_path(r"^(?:email|confirm-email|password/reset)(?:/|$)", lambda request: HttpResponseNotFound()),
    path("", include("allauth.urls")),
]
