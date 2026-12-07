from django.urls import include, path

from .views import AuditedActivateTOTPView, AuditedAuthenticateView

urlpatterns = [
    path("2fa/totp/activate/", AuditedActivateTOTPView.as_view(), name="mfa_activate_totp"),
    path("2fa/authenticate/", AuditedAuthenticateView.as_view(), name="mfa_authenticate"),
    path("", include("allauth.urls")),
]
