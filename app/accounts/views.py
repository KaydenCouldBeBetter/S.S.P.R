"""Keep account database changes and their required audit writes in the same transaction."""
import time
from urllib.parse import urlencode

from allauth.account.adapter import get_adapter
from allauth.account.internal.flows.password_change import finalize_password_change
from allauth.account.views import PasswordChangeView
from allauth.mfa.base.views import AuthenticateView
from allauth.mfa.models import Authenticator
from allauth.mfa.totp.views import ActivateTOTPView
from django.conf import settings
from django.core.exceptions import ValidationError
from django.contrib.auth.hashers import check_password
from django.db import Error, transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.views.decorators.http import require_POST
from django.shortcuts import redirect, render
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables

from .adapter import SESSION_VERIFIED_PASSWORD, credential_is_current, enrolled_totp_id
from .audit import (
    AuthAuditUnavailable, SESSION_LAST_ACTIVE, SESSION_LOCKED_AT, SESSION_STARTED_AT, SESSION_TOTP_ID,
    require_security_event,
)
from .forms import StaffChangePasswordForm
from .middleware import forced_sign_out
from .models import StaffUser


class AuditedActivateTOTPView(ActivateTOTPView):
    @transaction.atomic
    def form_valid(self, form):
        response = super().form_valid(form)
        request = self.request
        require_security_event(request, "MfaEnrolled", "Success", user=request.user)
        totp_id = enrolled_totp_id(request.user)

        def promote_session():
            now = time.time()
            request.session[SESSION_TOTP_ID] = totp_id
            request.session[SESSION_STARTED_AT] = now
            request.session[SESSION_LAST_ACTIVE] = now

        transaction.on_commit(promote_session)
        return response


class AuditedAuthenticateView(AuthenticateView):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        # allauth consumes a recovery code during form validation, before the sign-in audit. Refuse a sign-in
        # whose password was replaced or expired first, so a refused sign-in can't use up someone's last code.
        pending = self.stage.login.user
        current = StaffUser.objects.filter(pk=pending.pk).first()
        if current is None or not current.is_active or not credential_is_current(
            request.session, current, consume=False
        ):
            request.session.pop(SESSION_VERIFIED_PASSWORD, None)
            require_security_event(request, "SignInFailed", "Denied", user=current or pending)
            return redirect("account_login")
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

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        # This page doubles as the profile page. A forced first-sign-in change shows the password form only.
        if not user.must_change_password and enrolled_totp_id(user):
            codes = Authenticator.objects.filter(user=user, type=Authenticator.Type.RECOVERY_CODES).first()
            context["show_two_factor"] = True
            context["codes_left"] = len(codes.wrap().get_unused_codes()) if codes else 0
        return context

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
            active = user.is_active
            if active and not check_password(form.cleaned_data["oldpassword"], user.password):
                # Another session changed the password after this form was checked.
                form.add_error("oldpassword", get_adapter().validation_error("enter_current_password"))
                return self.form_invalid(form)
            if active:
                user.set_password(form.cleaned_data["password1"])
                user.must_change_password = False
                user.temporary_password_issued_at = None
                user.save(update_fields=["password", "must_change_password", "temporary_password_issued_at"])
                require_security_event(
                    request, "AccountChanged", "Success",
                    user=user, object_type="StaffPassword", object_id=user.pk,
                )
        if not active:
            # Disabled meanwhile: sign out outside the transaction, so the audit can't affect it.
            forced_sign_out(request, "AccountDisabled", user=user)
            return redirect("account_login")

        request.user = user
        finalize_password_change(request, user)  # Rotates the session key and keeps it signed in.
        return HttpResponseRedirect(self.get_success_url())


@method_decorator([never_cache, csrf_protect, sensitive_post_parameters()], name="dispatch")
class SessionLockView(View):
    """Recheck the password for a still-valid staff session with verified MFA."""

    template_name = "accounts/session_locked.html"

    def _safe_next(self, request):
        destination = request.POST.get("next", "") if request.method == "POST" else request.GET.get("next", "")
        if destination.startswith("/") and url_has_allowed_host_and_scheme(destination, allowed_hosts=set()):
            return destination
        return "/"

    def _context(self, request, **extra):
        """When and why the screen locked. Times are epoch seconds; the page shows them in local time."""
        manual_at = request.session.get(SESSION_LOCKED_AT)
        last_active = request.session.get(SESSION_LAST_ACTIVE)
        if type(manual_at) in (int, float):
            locked_at, manual = manual_at, True
        else:
            locked_at = last_active + settings.STAFF_IDLE_LOCK_SECONDS if type(last_active) in (int, float) else None
            manual = False
        return {
            "next": self._safe_next(request), "locked_at": locked_at, "manual": manual,
            "idle_minutes": settings.STAFF_IDLE_LOCK_SECONDS // 60, **extra,
        }

    def get(self, request):
        if not request.user.is_authenticated:
            return redirect("account_login")
        return render(request, self.template_name, self._context(request))

    def _lock(self, request):
        """Manual lock (spec 08 §9.1): the Lock button or "Lock now". Recorded without patient data."""
        # Lock first. Locking only protects, so it never waits on the audit: if the audit row can't be
        # written, the session stays locked and the failure is logged (without patient data).
        request.session[SESSION_LOCKED_AT] = time.time()
        # New session key: a request still in flight from before the lock holds the old key, so its
        # session save fails instead of writing back an unlocked session.
        request.session.cycle_key()
        try:
            require_security_event(request, "SignOut", "Success", user=request.user, object_type="SessionLock")
        except AuthAuditUnavailable:
            pass   # require_security_event already logged it
        destination = self._safe_next(request)
        return redirect(f"{request.path}?{urlencode({'next': destination})}")

    @sensitive_variables()
    def post(self, request):
        if not request.user.is_authenticated:
            return redirect("account_login")

        if request.POST.get("action") == "lock":
            if request.session.get(SESSION_LOCKED_AT):
                return redirect(f"{request.path}?{urlencode({'next': self._safe_next(request)})}")
            return self._lock(request)

        destination = self._safe_next(request)
        try:
            user = get_adapter(request).authenticate(
                request, username=request.user.username, password=request.POST.get("password", ""),
            )
        except ValidationError:
            return render(request, self.template_name, self._context(
                request, error="Too many attempts. Try again later.",
            ), status=429)
        if user is None or not user.is_active or user.pk != request.user.pk:
            return render(request, self.template_name, self._context(request, error="Incorrect password."))

        now = time.time()
        if now - request.session[SESSION_STARTED_AT] >= settings.STAFF_SESSION_MAX_SECONDS:
            forced_sign_out(request, "SessionLimit")
            return redirect("account_login")
        require_security_event(request, "SignIn", "Success", user=user, object_type="SessionUnlock")
        request.session.cycle_key()
        request.session[SESSION_LAST_ACTIVE] = now
        request.session.pop(SESSION_LOCKED_AT, None)
        return redirect(destination)


@never_cache
@require_POST
def session_keepalive(request):
    """"Stay signed in" on the idle warning (spec 08 §9.1). The middleware has already recorded the activity.

    Only that button calls this; ordinary page scripts never do, so a forgotten open tab still locks.
    A locked or signed-out session never reaches here: the middleware redirects it first.
    """
    if not request.user.is_authenticated:
        return HttpResponse(status=401)
    return HttpResponse(status=204)
