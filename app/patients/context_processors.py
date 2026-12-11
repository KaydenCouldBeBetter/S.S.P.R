"""Values every staff page needs for the shell (spec 08 §3.3, §9.1, §9.2)."""

import time

from django.conf import settings

from accounts.audit import SESSION_LAST_ACTIVE, SESSION_STARTED_AT
from clinical import break_glass_session

# The idle warning opens this many seconds before the lock (spec 08 §8: at least 20 s; we give 60 s).
IDLE_WARNING_SECONDS = 60


def shell(request):
    session = getattr(request, "session", None)
    active = session.get(break_glass_session.ACTIVE) if session is not None else None
    timing = break_glass_session.timing(active) if isinstance(active, dict) else None
    emergency_active = isinstance(active, dict) and not (timing and timing["expired"])
    last_active = session.get(SESSION_LAST_ACTIVE) if session is not None else None
    started = session.get(SESSION_STARTED_AT) if session is not None else None
    return {
        # The idle clock in shell.js starts from the server's last activity, not the page load: pages
        # that don't count as activity (Help) must not push the lock back. server_now corrects clock skew.
        "server_now": time.time(),
        "idle_last_active": last_active if type(last_active) in (int, float) else None,
        # The absolute limit: the page hides itself then, whatever the activity.
        "session_ends_at": started + settings.STAFF_SESSION_MAX_SECONDS if type(started) in (int, float) else None,
        "idle_seconds": settings.STAFF_IDLE_LOCK_SECONDS,
        "idle_warning_seconds": IDLE_WARNING_SECONDS,
        "emergency_active": emergency_active,
    }
