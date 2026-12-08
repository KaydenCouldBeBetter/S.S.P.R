"""Remember which patient a report is about without putting the patient in a URL.

A patient can be chosen only through an offer token printed next to that patient in the results of
an audited search or report. The token is signed, expires after five minutes and is bound to the
staff member, their login session and the report. Nothing about the results is stored server-side.
The choice is kept in the encrypted server-side session under an opaque handle, like the chart's
patient workspace.
"""

from secrets import token_urlsafe

from django.core import signing
from django.utils.crypto import constant_time_compare, salted_hmac

_SELECTED = "report_patient"
# Results stored by an earlier version of this module; no longer used.
_LEGACY_CHOICES = "report_patient_choices"
OFFER_MAX_AGE = 300


def patient_label(row):
    middle = f" {row['MiddleName']}" if row.get("MiddleName") else ""
    return f"{row['LastName']}, {row['FirstName']}{middle} · {row['DateOfBirth']:%m/%d/%Y}"


def _salt(report_code):
    return f"reports.patient-offer.{report_code}"


def _session_binding(request):
    # A digest, so the session key itself never appears in a page.
    key = request.session.session_key
    return salted_hmac("reports.patient-offer.session", key).hexdigest() if key else None


def offer_token(request, report_code, row):
    """A signed offer to choose this one patient for this report, in this login session."""
    if request.session.session_key is None:
        # A signed-in staff session always has a key; make sure an unsaved one gets it.
        request.session.save()
    return signing.dumps({
        "staff": request.user.pk,
        "session": _session_binding(request),
        "report": report_code,
        "patient": row["PatientId"],
        "label": patient_label(row),
    }, salt=_salt(report_code), compress=True)


def read_offer(request, report_code, token):
    """(patient_id, label) for a valid offer, or None.

    Replaying a valid token in the same session re-selects the patient it offered, which is harmless.
    Tampered, expired, other-user, other-session and other-report tokens are refused.
    """
    if not isinstance(token, str) or not token:
        return None
    try:
        offer = signing.loads(token, salt=_salt(report_code), max_age=OFFER_MAX_AGE)
    except signing.BadSignature:
        return None
    binding = _session_binding(request)
    if (
        not isinstance(offer, dict)
        or offer.get("report") != report_code
        or offer.get("staff") != request.user.pk
        or binding is None
        or not constant_time_compare(str(offer.get("session")), binding)
        or type(offer.get("patient")) is not int
        or not isinstance(offer.get("label"), str)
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


def drop_legacy(session):
    """Remove search results that older sessions stored before offers were signed."""
    if _LEGACY_CHOICES in session:
        del session[_LEGACY_CHOICES]


def selected_patient(session, report_code, handle):
    """(patient_id, label) for this report's handle, or None."""
    chosen = (session.get(_SELECTED) or {}).get(report_code)
    if chosen is not None and constant_time_compare(handle, chosen["handle"]):
        return chosen["patient_id"], chosen["label"]
    return None
