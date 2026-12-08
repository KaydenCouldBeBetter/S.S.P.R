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
    """Allow the next choice for this report to be any patient in these rows."""
    session[_CHOICES] = {
        "report": report_code,
        "patients": {str(row["PatientId"]): patient_label(row) for row in rows},
    }


def choose(session, report_code, patient_id):
    """Return a new handle for an offered patient, or None."""
    offered = session.get(_CHOICES) or {}
    label = (offered.get("patients") or {}).get(str(patient_id)) if offered.get("report") == report_code else None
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
