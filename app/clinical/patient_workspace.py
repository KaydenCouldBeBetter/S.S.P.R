"""Share the active patient selection between chart and vitals views."""

from secrets import token_urlsafe

from django.utils.crypto import constant_time_compare

_SESSION_PATIENT = "rooming_patient"


def select_patient(session, patient_id):
    handle = token_urlsafe(18)
    session[_SESSION_PATIENT] = {"handle": handle, "patient_id": patient_id}
    return handle


def selected_patient(session, handle):
    selected = session.get(_SESSION_PATIENT)
    if selected is not None and constant_time_compare(handle, selected["handle"]):
        return selected["patient_id"]
    return None
