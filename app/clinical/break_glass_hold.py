"""Open, check and close the server-side hold on an emergency access (see patients/models.py)."""

from django.core.exceptions import ImproperlyConfigured
from django.db import DEFAULT_DB_ALIAS, Error
from django.utils import timezone

from patients.models import BreakGlassHold

from .vitals import VitalsUnavailable

_UNAVAILABLE = "Emergency access is temporarily unavailable."


def _holds():
    return BreakGlassHold.objects.using(DEFAULT_DB_ALIAS)


def open_hold(break_glass_id, staff_user_id):
    try:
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
