"""Keep MFA database changes and their required audit writes in the same transaction."""
from allauth.mfa.base.views import AuthenticateView
from allauth.mfa.totp.views import ActivateTOTPView
from django.db import transaction

from .adapter import enrolled_totp_id
from .audit import SESSION_TOTP_ID, require_security_event


class AuditedActivateTOTPView(ActivateTOTPView):
    @transaction.atomic
    def form_valid(self, form):
        response = super().form_valid(form)
        request = self.request
        require_security_event(request, "MfaEnrolled", "Success", user=request.user)
        totp_id = enrolled_totp_id(request.user)

        def promote_session():
            request.session[SESSION_TOTP_ID] = totp_id

        transaction.on_commit(promote_session)
        return response


class AuditedAuthenticateView(AuthenticateView):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        # allauth consumes a recovery code during form validation, before the sign-in audit.
        return super().post(request, *args, **kwargs)
