"""Template tags for the S.S.P.R design system components (spec 08 §4)."""

from datetime import datetime, timezone as dt_timezone

from django import template
from django.forms import BaseForm
from django.utils import timezone
from django.utils.html import format_html

register = template.Library()

_BADGE_ICONS = {"critical": "alert", "warning": "alert", "info": "clock", "success": "check", "neutral": "pending"}


@register.simple_tag
def badge(tone, text, hidden_note=""):
    """A status pill: tone icon plus the status word (spec 08 §4.2). The word always states the status."""
    tone = tone if tone in _BADGE_ICONS else "neutral"
    note = format_html('<span class="visually-hidden">{}</span>', hidden_note) if hidden_note else ""
    return format_html(
        '<span class="badge tone-{}"><svg aria-hidden="true"><use href="#i-{}"/></svg>{}{}</span>',
        tone, _BADGE_ICONS[tone], text, note,
    )


@register.inclusion_tag("staff/_error_summary.html", takes_context=True)
def error_summary(context):
    """List each field error from the page's forms, with a link to the field (spec 08 §4.6).

    Only field errors are listed: they are the "values" the heading counts. Errors about the form as a
    whole (a wrong password, dates in the wrong order) stay where the template shows them, beside the form.
    Only forms the view has already validated are read (`_errors` is set), so rendering never runs
    validation itself. Messages are the forms' own error text, which never includes search terms.
    """
    items, seen = [], set()
    for value in context.flatten().values():
        if not isinstance(value, BaseForm) or id(value) in seen or getattr(value, "_errors", None) is None:
            continue
        seen.add(id(value))
        for field in value:
            if field.is_hidden:
                continue
            for error in field.errors:
                items.append({"label": field.label, "text": error, "href": f"#{field.id_for_label}" if field.auto_id else ""})
    return {"items": items}


@register.simple_tag
def local_time(moment):
    """A time shown in the workstation's local time (shell.js), with a UTC fallback without JS.

    The practice time zone is only readable through an audited procedure, so the server renders UTC and
    labels it; shell.js rewrites the text to the browser's clock ("1:40 PM"). Takes an aware datetime or
    a Unix timestamp. Never used for patient dates of birth or other PHI-bearing values.
    """
    if moment is None or moment == "":
        return ""
    if isinstance(moment, (int, float)):
        moment = datetime.fromtimestamp(moment, tz=dt_timezone.utc)
    elif timezone.is_naive(moment):
        moment = timezone.make_aware(moment, dt_timezone.utc)
    moment = moment.astimezone(dt_timezone.utc)
    return format_html(
        '<time datetime="{}" data-local-time="{}">{} UTC</time>',
        moment.isoformat(timespec="seconds"), int(moment.timestamp()), moment.strftime("%H:%M"),
    )


@register.filter
def hours_minutes(minutes):
    """120 -> "2 h 0 min"; 52 -> "52 min". Used for time left, never for clinical durations."""
    try:
        minutes = max(0, int(minutes))
    except (TypeError, ValueError):
        return ""
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if hours else f"{rest} min"
