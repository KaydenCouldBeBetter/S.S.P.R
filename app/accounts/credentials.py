"""Temporary-password lifetime and credential fingerprints (US-05).

A temporary password issued by a reset lasts 24 hours (Wave A design decision). One issued when an account is
created has no issue time and stays valid until its first use, as before.
Enke might ask why a password-hash fingerprint rather than the password. It is a SHA-256 of the stored hash, so
it changes when the credential changes, and it can't be turned back into the password or the hash.
"""

from datetime import timedelta
from hashlib import sha256

from django.utils import timezone

TEMPORARY_PASSWORD_HOURS = 24


def now():
    """Whole seconds in UTC, the precision the column stores. Tests replace this to move the clock."""
    return timezone.now().replace(microsecond=0)


def password_fingerprint(password_hash):
    """A digest that changes whenever the stored hash does. Kept in a session, never shown."""
    return sha256(password_hash.encode()).hexdigest()


def temporary_password_expires_at(user):
    """When a reset password stops working, or None if the account has no timed temporary password."""
    issued = user.temporary_password_issued_at
    if not user.must_change_password or issued is None:
        return None
    return issued + timedelta(hours=TEMPORARY_PASSWORD_HOURS)


def temporary_password_expired(user, at=None):
    """True from the deadline onward: at exactly 24 hours it is already expired."""
    deadline = temporary_password_expires_at(user)
    return deadline is not None and (at or now()) >= deadline
