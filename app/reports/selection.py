"""Remember which patient a report is about without putting the patient in a URL or a page token.

A patient can be chosen only through an offer printed next to that patient in the results of an
audited search or report. The page carries only the offer's random ID. The patient ID and the
name-and-birth-date label stay in the encrypted server-side session, keyed by that ID, with the
staff member, the report and an expiry five minutes out. The first attempt to use an offer removes
it, so each one works once. Unknown, used, expired, other-user, other-session and other-report
offers all get the same refusal. A session holds at most MAX_LIVE_OFFERS offers; expired ones are pruned on
every report request and whenever offers are issued, and the oldest go first beyond the cap.
The chosen patient is kept under a second opaque handle, like the chart's patient workspace.

Why this approach: an earlier version signed the label into the page token. Signing stops changes
but not reading, so the name and birth date sat in the page source, reusable for five minutes.
A random ID says nothing about the patient, and only the session that issued it can redeem it.
Enke might ask what happens if two tabs post the same offer at the same moment. Both requests load
the session before either saves it, so both can succeed. Both choose the offered patient for the
same staff member in that member's own session, and the later handle replaces the earlier one.
"""

import time
from secrets import token_urlsafe

from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

_SELECTED = "report_patient"
_OFFERS = "report_offers"
# Results stored by an earlier version of this module; no longer used.
_LEGACY_CHOICES = "report_patient_choices"
OFFER_MAX_AGE = 300
MAX_LIVE_OFFERS = 200
_OFFER_FIELDS = {"staff", "session", "report", "patient", "label", "expires"}


def patient_label(row):
    middle = f" {row['MiddleName']}" if row.get("MiddleName") else ""
    return f"{row['LastName']}, {row['FirstName']}{middle} · {row['DateOfBirth']:%m/%d/%Y}"


def _live(offer, now):
    return (
        isinstance(offer, dict)
        and set(offer) == _OFFER_FIELDS
        and isinstance(offer["expires"], (int, float))
        and offer["expires"] > now
        and type(offer["staff"]) is int
        and isinstance(offer["session"], str)
        and isinstance(offer["report"], str)
        and type(offer["patient"]) is int
        and isinstance(offer["label"], str)
    )


def _session_binding(request):
    # A keyed digest, so the session key itself never sits in the stored offer.
    key = request.session.session_key
    return salted_hmac("reports.patient-offer.session", key).hexdigest() if key else None


def _pruned(session, now):
    """This session's unexpired, well-formed offers, oldest first."""
    stored = session.get(_OFFERS)
    if not isinstance(stored, dict):
        return {}
    return {key: offer for key, offer in stored.items() if isinstance(key, str) and _live(offer, now)}


def _store(session, offers):
    if offers:
        session[_OFFERS] = offers
    elif _OFFERS in session:
        del session[_OFFERS]


@sensitive_variables()
def offer_tokens(request, report_code, rows):
    """Give each row a single-use offer ID for choosing that one patient for this report.

    At most MAX_LIVE_OFFERS rows get one, in the order shown; the oldest earlier offers make room.
    Rows past the cap get None and are shown without a link.
    """
    if request.session.session_key is None:
        # A signed-in staff session always has a key; make sure an unsaved one gets it.
        request.session.save()
    now = time.time()
    binding = _session_binding(request)
    offers = _pruned(request.session, now)
    issued = {}
    for row in rows:
        if len(issued) >= MAX_LIVE_OFFERS:
            row["offer"] = None
            continue
        offer_id = token_urlsafe(18)
        issued[offer_id] = {
            "staff": request.user.pk,
            "session": binding,
            "report": report_code,
            "patient": row["PatientId"],
            "label": patient_label(row),
            "expires": now + OFFER_MAX_AGE,
        }
        row["offer"] = offer_id
    keep = list(offers.items())[max(0, len(offers) + len(issued) - MAX_LIVE_OFFERS):]
    _store(request.session, {**dict(keep), **issued})


@sensitive_variables()
def read_offer(request, report_code, offer_id):
    """(patient_id, label) for a live offer made to this staff member, session and report, or None.

    Any offer ID that is presented is removed, so replaying or retrying it is refused.
    """
    if not isinstance(offer_id, str) or not offer_id:
        return None
    offers = _pruned(request.session, time.time())
    offer = offers.pop(offer_id, None)
    _store(request.session, offers)
    if (
        offer is None
        or offer["staff"] != request.user.pk
        or offer["report"] != report_code
        or not constant_time_compare(offer["session"], _session_binding(request) or "")
    ):
        return None
    return offer["patient"], offer["label"]


def select(session, report_code, patient_id, label):
    """Keep the choice under a new handle; any earlier handle for this report stops working."""
    handle = token_urlsafe(18)
    selected = dict(session.get(_SELECTED) or {})
    selected[report_code] = {"handle": handle, "patient_id": patient_id, "label": label}
    session[_SELECTED] = selected
    return handle


def forget(session, report_code, handle):
    """Drop this report's chosen patient only if it is still the one behind this handle.

    A stale tab's Change patient therefore cannot clear a newer selection.
    """
    selected = dict(session.get(_SELECTED) or {})
    chosen = selected.get(report_code)
    if chosen is not None and isinstance(handle, str) and constant_time_compare(handle, chosen["handle"]):
        del selected[report_code]
        session[_SELECTED] = selected


def tidy(session):
    """Prune expired or malformed offers and remove search results that older sessions stored."""
    if _LEGACY_CHOICES in session:
        del session[_LEGACY_CHOICES]
    if _OFFERS in session:
        stored = session[_OFFERS]
        offers = _pruned(session, time.time())
        if not isinstance(stored, dict) or len(offers) != len(stored):
            _store(session, offers)


def selected_patient(session, report_code, handle):
    """(patient_id, label) for this report's handle, or None."""
    chosen = (session.get(_SELECTED) or {}).get(report_code)
    if chosen is not None and constant_time_compare(handle, chosen["handle"]):
        return chosen["patient_id"], chosen["label"]
    return None
