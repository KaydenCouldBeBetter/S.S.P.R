"""Hold the break-glass steps in the encrypted session behind opaque, single-step handles.

Three slots, one per step, so a handle for one step never opens another:
  choices  the latest search results, so only a patient that search returned can be chosen
  pending  the chosen patient, waiting for a reason
  active   the started entry, with the database's break-glass ID and when it started
  ended    when the user last ended access, for the ended page; no patient data

Signing out, the session limit or a disabled account drops the session and with it the entry.
Enke might ask why the patient's name is in the session. It is shown back to the same staff member
so they can confirm who they are about to open; the session store is encrypted (accounts.encryption).
"""

import time
from secrets import token_urlsafe

from django.utils.crypto import constant_time_compare

CHOICES = "break_glass_choices"
PENDING = "break_glass_pending"
ACTIVE = "break_glass_active"
ENDED = "break_glass_ended"
MAX_CHOICES = 50
CHOICE_SECONDS = 5 * 60
PENDING_SECONDS = 10 * 60
EMERGENCY_SECONDS = 4 * 60 * 60   # matches DATEADD(hour, 4, ...) in api.usp_BreakGlass_Start


def label(patient):
    """The line staff use to confirm the patient. It is never put in a URL, log or audit row."""
    middle = f" {patient['MiddleName']}" if patient.get("MiddleName") else ""
    return f"{patient['LastName'].upper()}, {patient['FirstName']}{middle} · DOB {patient['DateOfBirth']:%m/%d/%Y}"


def _fresh(entry, seconds):
    issued = entry.get("issued") if isinstance(entry, dict) else None
    return type(issued) in (int, float) and 0 <= time.time() - issued < seconds


def tidy(session):
    """Drop expired or malformed entries. Called on every break-glass request."""
    if CHOICES in session and not _fresh(session[CHOICES], CHOICE_SECONDS):
        del session[CHOICES]
    if PENDING in session and not _fresh(session[PENDING], PENDING_SECONDS):
        del session[PENDING]
    active = session.get(ACTIVE)
    if ACTIVE in session and not (
        isinstance(active, dict) and {"handle", "patient_id", "break_glass_id"} <= set(active)
        and type(active["break_glass_id"]) is int and type(active["patient_id"]) is int
    ):
        del session[ACTIVE]


def remember_results(session, patients):
    """Keep a label for each patient in the latest search; a new search replaces the last one."""
    session[CHOICES] = {
        "issued": time.time(),
        "patients": {str(patient["PatientId"]): label(patient) for patient in patients[:MAX_CHOICES]},
    }
    session.pop(PENDING, None)


def choose(session, patient_id):
    """Turn a patient from the latest search into a reason-page handle, or None."""
    choices = session.pop(CHOICES, None)
    if not isinstance(choices, dict) or not _fresh(choices, CHOICE_SECONDS):
        return None
    patient_label = choices["patients"].get(str(patient_id))
    if patient_label is None:
        return None
    handle = token_urlsafe(18)
    session[PENDING] = {"handle": handle, "patient_id": patient_id, "label": patient_label, "issued": time.time()}
    return handle


def _matching(session, slot, handle):
    entry = session.get(slot)
    if isinstance(entry, dict) and constant_time_compare(handle, entry.get("handle", "")):
        return entry
    return None


def pending(session, handle):
    return _matching(session, PENDING, handle)


def start(session, chosen, break_glass_id):
    """Replace the pending step with an active entry under a new handle."""
    handle = token_urlsafe(18)
    session[ACTIVE] = {
        "handle": handle, "patient_id": chosen["patient_id"], "label": chosen["label"],
        "break_glass_id": break_glass_id, "started": time.time(),
    }
    session.pop(PENDING, None)
    return handle


def active(session, handle):
    return _matching(session, ACTIVE, handle)


def current_handle(session):
    entry = session.get(ACTIVE)
    return entry["handle"] if isinstance(entry, dict) else None


def end(session, handle):
    """Remove the active entry if the handle is current. Returns whether anything was removed."""
    if active(session, handle) is None:
        return False
    del session[ACTIVE]
    return True


def timing(entry, now=None):
    """When the access started and ends, and the minutes left, or None for an entry without a start time.

    The start is taken when api.usp_BreakGlass_Start returns, so it trails the database's StartedAtUtc by
    the round trip. The 4-hour expiry is still enforced in SQL; this is only for display.
    """
    started = entry.get("started") if isinstance(entry, dict) else None
    if type(started) not in (int, float):
        return None
    now = time.time() if now is None else now
    ends = started + EMERGENCY_SECONDS
    return {"started": started, "ends": ends, "minutes_left": max(0, int((ends - now) // 60)), "expired": now >= ends}


def mark_ended(session):
    session[ENDED] = {"at": time.time()}


def take_ended(session):
    """The time the user ended access, once, for the ended page; None if there is none."""
    entry = session.pop(ENDED, None)
    at = entry.get("at") if isinstance(entry, dict) else None
    return at if type(at) in (int, float) else None
