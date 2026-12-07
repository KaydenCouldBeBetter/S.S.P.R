"""Keep account database changes and their required audit writes in the same transaction."""
from allauth.account.adapter import get_adapter
from allauth.account.internal.flows.password_change import finalize_password_change
from allauth.account.views import PasswordChangeView
from allauth.mfa.base.views import AuthenticateView
from allauth.mfa.totp.views import ActivateTOTPView
from django.contrib.auth import logout
from django.contrib.auth.hashers import check_password
from django.db import Error, transaction
from django.http import HttpResponseRedirect
from django.shortcuts import redirect
from django.views.decorators.debug import sensitive_variables

from .adapter import enrolled_totp_id
from .audit import AuthAuditUnavailable, SESSION_TOTP_ID, require_security_event
from .forms import StaffChangePasswordForm
from .models import StaffUser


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


class AuditedPasswordChangeView(PasswordChangeView):
    """Change a staff password and clear a pending temporary password from account creation.

    The new hash, the cleared flag and the AccountChanged event commit together. The session is
    rotated only after that commit, so a failed audit leaves the old password and session in place.
    """

    form_class = StaffChangePasswordForm

    def get_default_success_url(self):
        # A new account goes on to MFA enrollment; an enrolled one goes to its home page.
        return get_adapter(self.request).get_login_redirect_url(self.request)

    @sensitive_variables()
    def form_valid(self, form):
        try:
            return self._change_password(form)
        except Error:
            pass
        raise AuthAuditUnavailable

    @sensitive_variables()
    def _change_password(self, form):
        request = self.request
        with transaction.atomic():
            # The lock keeps a concurrent disable or password change from being overwritten.
            user = StaffUser.objects.select_for_update().get(pk=request.user.pk)
            if not user.is_active:
                logout(request)
                return redirect("account_login")
            if not check_password(form.cleaned_data["oldpassword"], user.password):
                # Another session changed the password after this form was checked.
                form.add_error("oldpassword", get_adapter().validation_error("enter_current_password"))
                return self.form_invalid(form)

            user.set_password(form.cleaned_data["password1"])
            user.must_change_password = False
            user.save(update_fields=["password", "must_change_password"])
            require_security_event(
                request, "AccountChanged", "Success",
                user=user, object_type="StaffPassword", object_id=user.pk,
            )

        request.user = user
        finalize_password_change(request, user)  # Rotates the session key and keeps it signed in.
        return HttpResponseRedirect(self.get_success_url())
