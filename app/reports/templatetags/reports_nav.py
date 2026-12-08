"""Navigation helper: show the Reports link only to roles that have a report."""

from django import template

from reports.service import reports_for

register = template.Library()


@register.filter
def has_reports(user):
    return bool(getattr(user, "is_authenticated", False) and reports_for(user))
