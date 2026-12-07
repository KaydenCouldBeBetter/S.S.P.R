from django.urls import include, path

from .views import AuditedActivateTOTPView, AuditedAuthenticateView, AuditedPasswordChangeView

urlpatterns = [
    path("2fa/totp/activate/", AuditedActivateTOTPView.as_view(), name="mfa_activate_totp"),
    path("2fa/authenticate/", AuditedAuthenticateView.as_view(), name="mfa_authenticate"),
    path("password/change/", AuditedPasswordChangeView.as_view(), name="account_change_password"),
    path("", include("allauth.urls")),
]
