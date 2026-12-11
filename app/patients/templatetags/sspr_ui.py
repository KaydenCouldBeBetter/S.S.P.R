"""Template tags for the S.S.P.R design system components (spec 08 §4)."""

from datetime import datetime, timezone as dt_timezone

from django import template
from django.forms import BaseForm
from django.utils import timezone
from django.utils.html import format_html

register = template.Library()

_BADGE_ICONS = {"critical": "alert", "warning": "alert", "info": "clock", "success": "check", "neutral": "pending"}


@register.simple_tag
def badge(tone, text, hidden_note="", icon=""):
    """A status pill: tone icon plus the status word (spec 08 §4.2). The word always states the status."""
    tone = tone if tone in _BADGE_ICONS else "neutral"
    icon = icon if icon in _BADGE_ICONS.values() else _BADGE_ICONS[tone]
    note = format_html('<span class="visually-hidden">{}</span>', hidden_note) if hidden_note else ""
    return format_html(
        '<span class="badge tone-{}"><svg aria-hidden="true"><use href="#i-{}"/></svg>{}{}</span>',
        tone, icon, text, note,
    )


@register.inclusion_tag("staff/_error_summary.html", takes_context=True)
def error_summary(context):
    """List each error from the page's forms, with a link to the field (spec 08 §4.6).

    Errors about the form as a whole ("Enter at least one measurement") are listed too, linked to the
    form's first visible field, so a refused form always gets a summary; they also stay beside the form.
    Hidden-field errors are left out (the template shows them beside the form). Only forms the view has already validated are read (`_errors` is set), so rendering never runs
    validation itself. Messages are the forms' own error text, which never includes search terms.
    """
    items, seen = [], set()
    for value in context.flatten().values():
        if not isinstance(value, BaseForm) or id(value) in seen or getattr(value, "_errors", None) is None:
            continue
        seen.add(id(value))
        visible = [field for field in value if not field.is_hidden]
        first = f"#{visible[0].id_for_label}" if visible and value.auto_id else ""
        for error in value.non_field_errors():
            items.append({"label": "", "text": error, "href": first})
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


@register.simple_tag
def utc_now():
    """The current time, for "Run … by …" lines; shown through local_time or local_datetime."""
    return timezone.now()


@register.simple_tag
def local_datetime(moment):
    """A date and time on the workstation's clock: "Today 1:40 PM" or "Dec 10, 2026 4:40 PM" (shell.js).

    Without JS it reads "Dec 10, 2026 21:40 UTC". Same rules as local_time: never for PHI-bearing values.
    """
    if moment is None or moment == "":
        return ""
    if timezone.is_naive(moment):
        moment = timezone.make_aware(moment, dt_timezone.utc)
    moment = moment.astimezone(dt_timezone.utc)
    return format_html(
        '<time datetime="{}" data-local-time="{}" data-local-format="relative">{} {}:{} UTC</time>',
        moment.isoformat(timespec="seconds"), int(moment.timestamp()),
        f"{moment:%b} {moment.day}, {moment.year}", f"{moment:%H}", f"{moment:%M}",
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


_SEVERITY_ORDER = {"severe": 0, "moderate": 1, "mild": 2}
BANNER_ALLERGY_LIMIT = 3


def _is_anaphylaxis(allergy):
    return "anaphyla" in (allergy.get("Reaction") or "").lower()


def allergy_view(allergies, review=None):
    """The allergy states of spec 08 §6, from data the chart read already returns.

    - recorded: one entry per active allergy, most severe first. Critical when severe or anaphylaxis.
    - no_known: none active, and the latest review with the patient came after every allergy change
      (the review is the confirmation).
    - unconfirmed: none active, but an allergy was changed (made inactive, marked in error) after the
      latest review, so that review confirmed a different list. Warning, like not_recorded.
    - not_recorded: none active and never reviewed. Never blank, and never styled like no_known.
    A conflict is an anaphylaxis reaction whose severity is recorded as anything other than Severe.
    """
    if allergies is None:
        return None
    items = []
    for allergy in allergies:
        severity = (allergy.get("Severity") or "").strip()
        anaphylaxis = _is_anaphylaxis(allergy)
        items.append({
            "row": allergy,
            "critical": severity.lower() == "severe" or anaphylaxis,
            "conflict": anaphylaxis and bool(severity) and severity.lower() != "severe",
        })
    items.sort(key=lambda item: (
        not item["critical"], _SEVERITY_ORDER.get((item["row"].get("Severity") or "").lower(), 3),
        (item["row"].get("Allergen") or "").lower(),
    ))
    shown = items if len(items) <= BANNER_ALLERGY_LIMIT else items[:2]
    if items:
        state = "recorded"
    elif review and review.get("ChangedSinceReview") is False:   # fails safe: a missing flag isn't "confirmed"
        state = "no_known"
    elif review:
        state = "unconfirmed"
    else:
        state = "not_recorded"
    return {
        "state": state, "items": items, "shown": shown, "more": len(items) - len(shown),
        "conflicts": [item for item in items if item["conflict"]], "review": review,
    }


@register.inclusion_tag("patients/chart/_allergy_line.html", takes_context=True)
def allergy_line(context, allergies, review=None):
    """Banner line 2. Links to the Allergies tab only on chart pages, which have a handle."""
    return {"view": allergy_view(allergies, review), "handle": context.get("handle"),
            "linkable": context.get("allergies_linkable", True) and bool(context.get("handle"))}


@register.simple_tag
def allergy_state(allergies, review=None):
    return allergy_view(allergies, review)


@register.filter
def allergy_conflict(allergy):
    """True when an anaphylaxis reaction is recorded with a severity other than Severe (spec 08 §6)."""
    severity = (allergy.get("Severity") or "").strip().lower() if isinstance(allergy, dict) else ""
    return isinstance(allergy, dict) and _is_anaphylaxis(allergy) and bool(severity) and severity != "severe"


@register.filter
def age_years(birth_date):
    """Whole years from a date of birth to today in the server's time zone; "" when there is no date."""
    if not birth_date:
        return ""
    today = timezone.localdate()
    return today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))


@register.filter
def phone_display(phone):
    """2025550101 -> (202) 555-0101. Anything that is not exactly 10 digits is shown as stored."""
    phone = phone or ""
    if len(phone) == 10 and phone.isascii() and phone.isdigit():
        return f"({phone[:3]}) {phone[3:6]}-{phone[6:]}"
    return phone


@register.simple_tag
def has_similar_names(patients):
    """True when two or more search results share a last name, so staff are told to confirm identity."""
    seen = set()
    for patient in patients or ():
        name = (patient.get("LastName") or "").casefold()
        if name in seen:
            return True
        seen.add(name)
    return False


@register.filter
def masked_id(value):
    """An insurance member ID shown as •••• and its last 4 characters (spec 08 §9.3)."""
    value = str(value or "")
    return f"•••• {value[-4:]}" if len(value) > 4 else "••••"


# Sign-in and its steps use the brand-only layout even for a signed-in user (spec 08 §3.7): the
# authenticator setup and recovery codes, and re-entering a password or code before a sensitive change.
_BRAND_VIEWS = {
    "account_login", "mfa_authenticate", "mfa_activate_totp", "mfa_view_recovery_codes",
    "mfa_generate_recovery_codes", "account_reauthenticate", "mfa_reauthenticate",
}


@register.filter
def is_brand_page(request):
    """True for pages shown in the brand-only card: signed out, a forced password change, or a sign-in step."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or getattr(user, "must_change_password", False):
        return True
    return getattr(request.resolver_match, "url_name", None) in _BRAND_VIEWS
