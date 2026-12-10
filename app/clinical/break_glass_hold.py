"""Open, check and close the server-side hold on an emergency access (see patients/models.py)."""

from django.contrib.auth.signals import user_logged_out
from django.core.exceptions import ImproperlyConfigured
from django.db import DEFAULT_DB_ALIAS, Error, transaction
from django.dispatch import receiver
from django.utils import timezone

from accounts.models import StaffUser
from patients.models import BreakGlassHold

from .vitals import VitalsUnavailable

_UNAVAILABLE = "Emergency access is temporarily unavailable."


def _holds():
    return BreakGlassHold.objects.using(DEFAULT_DB_ALIAS)


def open_hold(break_glass_id, staff_user_id):
    """Open the hold for a new entry and end every other open hold of this user, in one transaction.

    The user's own account row is locked first, so two starts at once run one after the other and exactly
    one hold is left open. If any step fails nothing changes: the new entry stays unpublished and the old
    hold stays as it was.
    """
    try:
        with transaction.atomic(using=DEFAULT_DB_ALIAS):
            list(StaffUser.objects.using(DEFAULT_DB_ALIAS).select_for_update().filter(pk=staff_user_id).values_list("pk"))
            _holds().filter(staff_user_id=staff_user_id, ended_at__isnull=True).update(ended_at=timezone.now())
            _holds().create(break_glass_id=break_glass_id, staff_user_id=staff_user_id)
    except (Error, ImproperlyConfigured):
        pass
    else:
        return
    # Raise outside the handler so driver diagnostics stay out of the exception chain.
    raise VitalsUnavailable(_UNAVAILABLE)


def is_open(break_glass_id, staff_user_id):
    """True only for this user's own hold that has not been ended. Checked on every chart load."""
    try:
        return _holds().filter(
            break_glass_id=break_glass_id, staff_user_id=staff_user_id, ended_at__isnull=True,
        ).exists()
    except (Error, ImproperlyConfigured):
        pass
    raise VitalsUnavailable(_UNAVAILABLE)


def close_hold(break_glass_id, staff_user_id):
    """End the hold in one UPDATE, so a racing request can't undo it. Returns whether it was open."""
    try:
        return _holds().filter(
            break_glass_id=break_glass_id, staff_user_id=staff_user_id, ended_at__isnull=True,
        ).update(ended_at=timezone.now()) == 1
    except (Error, ImproperlyConfigured):
        pass
    raise VitalsUnavailable(_UNAVAILABLE)


def close_all_holds(staff_user_id):
    """End every open hold of one user. Used when they sign out."""
    try:
        _holds().filter(staff_user_id=staff_user_id, ended_at__isnull=True).update(ended_at=timezone.now())
    except (Error, ImproperlyConfigured):
        pass
    else:
        return
    raise VitalsUnavailable(_UNAVAILABLE)


@receiver(user_logged_out)
def _end_holds_on_sign_out(sender, request=None, user=None, **kwargs):
    """Sign-out, including the forced ones (session limit, disabled account), ends the user's emergency access.

    Best effort: the session that held the handle is gone either way, so a failure here leaves nothing reachable.
    A session that simply expires, with no sign-out, has no hook; its hold stays unreachable until the entry's
    four hours pass or the user's next start ends it.
    """
    if user is not None and getattr(user, "pk", None) is not None:
        try:
            close_all_holds(user.pk)
        except VitalsUnavailable:
            pass
