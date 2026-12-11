"""Navigation helper: show the Reports link only to roles that have a report."""

from django import template

from reports.service import reports_for

register = template.Library()


@register.filter
def has_reports(user):
    return bool(getattr(user, "is_authenticated", False) and reports_for(user))


@register.filter
def report_menu(user):
    """The reports this user's role may run, for the side list on every report page (spec 08 §9.5)."""
    return reports_for(user) if getattr(user, "is_authenticated", False) else []


# Reports whose results carry no patient identifiers: visit counts only, and staff security events.
# Visit volume has counts only. Security events names patients and emergency-access reasons for the
# Practice Manager; the System Admin's projection hides them.
_NO_PATIENT_DATA = {"RPT-5"}
_PATIENT_DATA_UNLESS_ADMIN = {"RPT-8"}


@register.filter
def contains_phi(report, is_admin=False):
    """True when the report's results can name patients for this viewer, so the page shows the handling notice."""
    code = getattr(report, "code", None)
    if code in _NO_PATIENT_DATA:
        return False
    return not (code in _PATIENT_DATA_UNLESS_ADMIN and is_admin)
