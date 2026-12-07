"""Use Axes' login policy and signals with a database-backed rolling window."""
from axes.handlers.database import AxesDatabaseHandler
from axes.helpers import get_client_username, get_cool_off, get_failure_limit
from axes.signals import user_locked_out
from django.db import transaction

from .audit import normalize_attempted_username
from .models import StaffLockoutWindow


def recent_failures(window, now, duration):
    cutoff = (now - duration).timestamp()
    return [timestamp for timestamp in window.failures if timestamp > cutoff]


class StaffLockoutHandler(AxesDatabaseHandler):
    """Count password failures by username across addresses and application workers."""

    def get_failures(self, request, credentials=None):
        username = get_client_username(request, credentials)
        now = request.axes_attempt_time
        window = StaffLockoutWindow.objects.filter(username=username, expires_at__gt=now).first()
        if window is None:
            return 0
        if window.locked_until and window.locked_until > now:
            return get_failure_limit(request, credentials)
        return len(recent_failures(window, now, get_cool_off(request)))

    def user_login_failed(self, sender, credentials, request=None, **kwargs):
        if request is None or self.is_whitelisted(request, credentials):
            return
        username = get_client_username(request, credentials)
        if not username:
            return

        if not request.axes_locked_out:
            now = request.axes_attempt_time
            duration = get_cool_off(request)
            StaffLockoutWindow.objects.filter(expires_at__lte=now).delete()
            with transaction.atomic():
                window, _ = StaffLockoutWindow.objects.select_for_update().get_or_create(
                    username=username, defaults={"expires_at": now + duration}
                )
                if window.locked_until and window.locked_until > now:
                    request.axes_locked_out = True
                else:
                    failures = recent_failures(window, now, duration)
                    failures.append(now.timestamp())
                    window.failures = failures
                    window.expires_at = now + duration
                    request.axes_failures_since_start = len(failures)
                    if len(failures) >= get_failure_limit(request, credentials):
                        window.locked_until = window.expires_at
                        request.axes_locked_out = True
                    window.save(update_fields=["failures", "expires_at", "locked_until"])

        if request.axes_locked_out:
            request.axes_credentials = credentials
            user_locked_out.send(
                "axes", request=request, username=username, ip_address=request.axes_ip_address
            )

    def reset_user_attempts(self, request, credentials=None):
        username = get_client_username(request, credentials)
        count, _ = StaffLockoutWindow.objects.filter(username=username).delete()
        return count + super().reset_user_attempts(request, credentials)

    def reset_attempts(self, *, ip_address=None, username=None, ip_or_username=False):
        count = 0
        if not ip_address or (ip_or_username and username):
            windows = StaffLockoutWindow.objects.all()
            if username:
                windows = windows.filter(username=normalize_attempted_username(username))
            count, _ = windows.delete()
        return count + super().reset_attempts(
            ip_address=ip_address, username=username, ip_or_username=ip_or_username
        )
