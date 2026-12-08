"""Keep the Front Desk patient selection separate from chart and vitals."""

from clinical import patient_workspace

_SLOT = "front_desk_patient"


def select_patient(session, patient_id):
    return patient_workspace.select_patient(session, patient_id, slot=_SLOT)


def selected_patient(session, handle):
    return patient_workspace.selected_patient(session, handle, slot=_SLOT)
