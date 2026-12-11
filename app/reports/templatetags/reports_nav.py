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
_NO_PATIENT_DATA = {"RPT-5", "RPT-8"}


@register.filter
def contains_phi(report):
    """True when the report's results name patients, so the page shows the handling notice."""
    return getattr(report, "code", None) not in _NO_PATIENT_DATA
