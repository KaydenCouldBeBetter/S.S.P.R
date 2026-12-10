"""System Admin account pages. Clinical data is outside this workspace."""

import time
from functools import wraps
from secrets import token_urlsafe

from allauth.mfa.models import Authenticator
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db import Error
from django.db.models import Case, Exists, OuterRef, Q, Subquery, Value, When
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.debug import SafeExceptionReporterFilter
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from . import staff_admin
from .audit import AuthAuditUnavailable, require_security_event
from .forms import StaffAccountCreateForm
from .models import Role, StaffLockoutWindow, StaffUser

RESET_CONFIRMATION = "staff_reset_confirmation"
RESET_CONFIRMATION_SECONDS = 10 * 60
_STATUS_LABELS = {
    "active": "Active",
    "locked": "Locked",
    "pending": "New password needed",
    "disabled": "Disabled",
}


class StaffAdminExceptionFilter(SafeExceptionReporterFilter):
    def get_safe_cookies(self, request):
        if request is not None and self.is_active(request):
            return dict.fromkeys(request.COOKIES, self.cleansed_substitute)
        return super().get_safe_cookies(request)

    def get_traceback_frame_variables(self, request, tb_frame):
        if self.is_active(request):
            return [(name, self.cleansed_substitute) for name in tb_frame.f_locals]
        return super().get_traceback_frame_variables(request, tb_frame)


def _unavailable():
    return HttpResponse("Staff administration is temporarily unavailable.", status=503)


def _admin_view(view):
    @never_cache
    @sensitive_post_parameters()
    @csrf_protect
    @wraps(view)
    @sensitive_variables()
    def guarded(request, *args, **kwargs):
        request.exception_reporter_filter = StaffAdminExceptionFilter()
        if not request.user.is_authenticated:
            return redirect_to_login(request.path, reverse("account_login"))
        try:
            staff_admin.require_staff_admin(request)
            return view(request, *args, **kwargs)
        except staff_admin.StaffAdminDenied:
            try:
                require_security_event(
                    request, "AccessDenied", "Denied", user=request.user, object_type="StaffAdmin",
                )
            except AuthAuditUnavailable:
                return _unavailable()
            return HttpResponse("Only an active System Admin can administer staff accounts.", status=403)
        except staff_admin.StaffAccountNotFound:
            return HttpResponse("Staff account was not found.", status=404)
        except (staff_admin.StaffAdminUnavailable, Error):
            return _unavailable()

    return guarded


def _accounts():
    locks = StaffLockoutWindow.objects.filter(username=OuterRef("username"), locked_until__gt=timezone.now())
    totp = Authenticator.objects.filter(user_id=OuterRef("pk"), type=Authenticator.Type.TOTP)
    return StaffUser.objects.defer("password").annotate(
        locked_until=Subquery(locks.values("locked_until")[:1]), has_totp=Exists(totp),
    ).annotate(account_status=Case(
        When(is_active=False, then=Value("disabled")),
        When(locked_until__isnull=False, then=Value("locked")),
        When(must_change_password=True, then=Value("pending")),
        default=Value("active"),
    ))


@_admin_view
@require_http_methods(["GET", "HEAD", "POST"])
def staff_admin_accounts(request):
    filters = request.POST if request.method == "POST" else {}
    query = filters.get("q", "").strip()[:150]
    role = filters.get("role", "")
    status = filters.get("status", "")
    accounts = _accounts().order_by("last_name", "first_name", "username")
    if query:
        accounts = accounts.filter(
            Q(username__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query)
        )
    if role in Role.values:
        accounts = accounts.filter(role_code=role)
    if status in _STATUS_LABELS:
        accounts = accounts.filter(account_status=status)
    return render(request, "accounts/staff_list.html", {
        "accounts": accounts, "q": query, "role": role, "status": status,
        "roles": Role.choices, "statuses": _STATUS_LABELS,
    })


@_admin_view
@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_variables()
def staff_admin_create(request):
    form = StaffAccountCreateForm(request.POST if request.method == "POST" else None)
    if request.method != "POST":
        return render(request, "accounts/staff_create.html", {"form": form})
    if form.is_valid():
        try:
            handoff = staff_admin.create_staff_account(request, **form.cleaned_data)
        except staff_admin.StaffAdminInvalid as error:
            form.add_error(None, str(error))
        else:
            # Return directly after the commit. Do not put the credential in messages, a session or a redirect.
            return render(request, "accounts/staff_handoff.html", {
                "staff_name": form.cleaned_data["first_name"], "account_id": handoff.staff_id,
                "temporary_password": handoff.take_temporary_password(),
            })
    return render(request, "accounts/staff_create.html", {"form": form}, status=400)


@_admin_view
@require_http_methods(["GET", "HEAD"])
def staff_admin_detail(request, staff_id):
    account = get_object_or_404(_accounts(), pk=staff_id)
    return render(request, "accounts/staff_detail.html", {"account": account})


@_admin_view
@require_http_methods(["GET", "HEAD", "POST"])
def staff_admin_action(request, staff_id, action):
    account = get_object_or_404(_accounts(), pk=staff_id)
    if request.method == "POST":
        if action == "disable":
            changed = staff_admin.disable_staff_account(request, target_id=staff_id)
            message = "Account disabled." if changed else "This account is already disabled."
        else:
            changed = staff_admin.unlock_staff_account(request, target_id=staff_id)
            message = "Password lockout cleared." if changed else "There is no password lockout to clear."
        messages.info(request, message)
        return redirect("staff_admin_detail", staff_id=staff_id)
    return render(request, "accounts/staff_confirm.html", {"account": account, "action": action})


def _reset_confirmation_is_current(confirmation, staff_id):
    issued = confirmation.get("issued") if isinstance(confirmation, dict) else None
    return (
        type(issued) in (int, float) and 0 <= time.time() - issued < RESET_CONFIRMATION_SECONDS
        and confirmation.get("staff_id") == staff_id and isinstance(confirmation.get("fingerprint"), str)
        and isinstance(confirmation.get("nonce"), str)
    )


@_admin_view
@require_http_methods(["GET", "HEAD", "POST"])
def staff_admin_reset_password(request, staff_id):
    """Confirm, then issue a temporary password that is shown once in this response only.

    The confirmation page remembers a fingerprint of the account's password hash and a nonce that is also in its
    form. The reset runs only if the form's nonce is the latest one and the hash still matches, so a double
    click, a refresh, an older tab or a second admin can't issue a second password or spend a newer confirmation.
    """
    account = get_object_or_404(_accounts(), pk=staff_id)
    try:
        if request.method != "POST":
            fingerprint = staff_admin.reset_fingerprint(request, target_id=staff_id)
            nonce = token_urlsafe(18)
            request.session[RESET_CONFIRMATION] = {
                "staff_id": staff_id, "fingerprint": fingerprint, "nonce": nonce, "issued": time.time(),
            }
            return render(request, "accounts/staff_reset_confirm.html", {"account": account, "confirmation": nonce})

        confirmation = request.session.get(RESET_CONFIRMATION)
        if not _reset_confirmation_is_current(confirmation, staff_id):
            request.session.pop(RESET_CONFIRMATION, None)
            messages.info(request, "Confirm the password reset again.")
            return redirect("staff_admin_reset_password", staff_id=staff_id)
        submitted = request.POST.get("confirmation", "")
        if not constant_time_compare(submitted, confirmation["nonce"]):
            # An older page. Leave the newer confirmation alone: it is still the one to submit.
            messages.error(request, "That confirmation page is out of date. Open Reset password again.")
            return redirect("staff_admin_detail", staff_id=staff_id)
        # One use: the confirmation is spent whether or not the reset goes through.
        request.session.pop(RESET_CONFIRMATION, None)
        handoff = staff_admin.reset_staff_password(
            request, target_id=staff_id, expected_fingerprint=confirmation["fingerprint"],
        )
    except staff_admin.StaffAdminInvalid as error:
        messages.error(request, str(error))
        return redirect("staff_admin_detail", staff_id=staff_id)
    except staff_admin.StaffAdminConflict:
        messages.error(request, "This account's password changed after you confirmed. Check it, then confirm again.")
        return redirect("staff_admin_detail", staff_id=staff_id)
    # Return directly after the commit. Do not put the credential in messages, a session or a redirect.
    return render(request, "accounts/staff_handoff.html", {
        "staff_name": account.first_name or account.username, "account_id": account.pk, "account": account,
        "temporary_password": handoff.take_temporary_password(), "expires_at": handoff.expires_at, "reset": True,
    })
