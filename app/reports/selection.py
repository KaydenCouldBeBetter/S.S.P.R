"""Remember which patient a report is about without putting the patient in a URL.

A patient can be chosen only from the rows of an audited search or report that the same session
just received. The choice is kept in the encrypted server-side session under an opaque handle,
like the chart's patient workspace. The label shown on the page is taken from those rows.
"""

from secrets import token_urlsafe

from django.utils.crypto import constant_time_compare

_CHOICES = "report_patient_choices"
_SELECTED = "report_patient"


def patient_label(row):
    middle = f" {row['MiddleName']}" if row.get("MiddleName") else ""
    return f"{row['LastName']}, {row['FirstName']}{middle} · {row['DateOfBirth']:%m/%d/%Y}"


def offer(session, report_code, rows):
    """Allow one choice for this report from these rows. The page must send back the returned nonce,
    so a form from an earlier search or another tab cannot choose."""
    nonce = token_urlsafe(18)
    session[_CHOICES] = {
        "report": report_code,
        "nonce": nonce,
        "patients": {str(row["PatientId"]): patient_label(row) for row in rows},
    }
    return nonce


def clear_offer(session):
    session.pop(_CHOICES, None)


def forget(session, report_code):
    """Drop this report's chosen patient, so its old handle stops working."""
    selected = dict(session.get(_SELECTED) or {})
    if selected.pop(report_code, None) is not None:
        session[_SELECTED] = selected


def choose(session, report_code, patient_id, nonce):
    """Return a new handle for a patient in the offer this page displayed, or None."""
    offered = session.get(_CHOICES) or {}
    if (
        offered.get("report") != report_code
        or not isinstance(nonce, str)
        or not constant_time_compare(nonce, offered.get("nonce", ""))
    ):
        return None
    label = (offered.get("patients") or {}).get(str(patient_id))
    if label is None:
        return None
    handle = token_urlsafe(18)
    selected = dict(session.get(_SELECTED) or {})
    selected[report_code] = {"handle": handle, "patient_id": patient_id, "label": label}
    session[_SELECTED] = selected
    session.pop(_CHOICES, None)
    return handle


def selected_patient(session, report_code, handle):
    """(patient_id, label) for this report's handle, or None."""
    chosen = (session.get(_SELECTED) or {}).get(report_code)
    if chosen is not None and constant_time_compare(handle, chosen["handle"]):
        return chosen["patient_id"], chosen["label"]
    return None
