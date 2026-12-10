"""Server-side record that an emergency access is still held (US-20).

Why a table? The session holds the grant's handle, but the database session backend saves the whole session
on every request, so a slow request that loaded the session before "End emergency access" could save its old
copy back and bring the grant back. This row is outside the session: ending sets `ended_at` in one UPDATE, and
every chart load checks it. It holds no patient data and no reason; the ledger keeps those.
Enke might ask why this isn't in audit.BreakGlassAccess. That ledger is append-only by design, so an entry can't
be marked ended. The entry's own four-hour expiry still applies in SQL.
"""

from django.db import models
from django.utils import timezone


class BreakGlassHold(models.Model):
    break_glass_id = models.BigIntegerField(primary_key=True, db_column="BreakGlassId")
    staff_user_id = models.IntegerField(db_column="StaffUserId")
    started_at = models.DateTimeField(default=timezone.now, db_column="StartedAt")
    ended_at = models.DateTimeField(null=True, blank=True, db_column="EndedAt")

    class Meta:
        db_table = "BreakGlassHold"
