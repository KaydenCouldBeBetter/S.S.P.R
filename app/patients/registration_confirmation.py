"""Store an expiring, single-use receipt for a confirmation.

Only a keyed digest of the staff ID, login session and normalized details
is stored. A separate expiring Django session record lets every web worker
atomically claim the same receipt without storing demographics in web tables.
"""

import json
import re
from datetime import timedelta

from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.core.serializers.json import DjangoJSONEncoder
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

_RECEIPT = "registration_warning_digest"


@sensitive_variables()
def _digest(staff_id, login_session_key, details):
    data = json.dumps([staff_id, login_session_key, details], cls=DjangoJSONEncoder, sort_keys=True)
    return salted_hmac("patients.registration.confirmation", data, algorithm="sha256").hexdigest()


@sensitive_variables()
def issue_confirmation(staff_id, login_session_key, details, *, ttl=timedelta(minutes=5)):
    if not login_session_key:
        return None
    receipt = SessionStore()
    receipt[_RECEIPT] = _digest(staff_id, login_session_key, details)
    # Keep the original deadline even if the session middleware resaves this row.
    receipt.set_expiry(timezone.now() + ttl)
    receipt.create()
    return receipt.session_key


@sensitive_variables()
def claim_confirmation(token, staff_id, login_session_key, details):
    if not login_session_key or not isinstance(token, str) or not re.fullmatch(r"[a-z0-9]{32}", token):
        return False
    receipt = Session.objects.filter(session_key=token, expire_date__gt=timezone.now())
    encoded = receipt.values_list("session_data", flat=True).first()
    if not encoded:
        return False
    actual = SessionStore().decode(encoded).get(_RECEIPT)
    if not isinstance(actual, str) or not constant_time_compare(actual, _digest(staff_id, login_session_key, details)):
        return False
    # Only one request can delete this exact unexpired row, even across workers.
    count, _ = receipt.filter(session_data=encoded, expire_date__gt=timezone.now()).delete()
    return count == 1
