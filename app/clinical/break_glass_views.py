"""US-20 emergency access pages. The contract is docs/break-glass.md.

GET pages write nothing except the chart read, which is itself an audited View. Every other step is a
CSRF-protected POST, so the patient, the search terms and the reason never appear in a URL.
Enke might ask what a Provider sees at this URL. A 403 and one AccessDenied row without patient data,
written before any other check, as the report pages do.
"""

from django import forms
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse, HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

from accounts.audit import client_ip
from patients import service as patient_service
from patients.forms import PatientSearchForm
from patients.views import PatientSearchExceptionFilter

from . import break_glass, break_glass_hold, break_glass_session as state, vitals

_DENIED = "You do not have access to emergency access."
_UNAVAILABLE = "Emergency access is temporarily unavailable. Try again later."
_NOT_FOUND = "The selected emergency access was not found."
_CHOOSE = "Choose a patient from the latest search results."


class ReasonForm(forms.Form):
    reason = forms.CharField(
        label="Reason for emergency access",
        widget=forms.Textarea(attrs={"rows": 4, "maxlength": break_glass.REASON_MAX, "autocomplete": "off"}),
        help_text=f"At least {break_glass.REASON_MIN} characters. Do not include other patients' details.",
        error_messages={"required": "Enter the reason for emergency access."},
        strip=False,
    )

    def clean_reason(self):
        try:
            return break_glass.clean_reason(self.cleaned_data["reason"])
        except vitals.VitalsInvalid as problem:
            raise forms.ValidationError(str(problem)) from None


def _response(message, status):
    return HttpResponse(message, status=status, content_type="text/plain")


def _denial(request):
    """None when an active Nurse or Medical Assistant may continue; otherwise a refusal, audited."""
    actor = request.user
    if not actor.is_authenticated:
        return redirect_to_login(request.path, reverse("account_login"))
    if actor.is_active:
        if actor.role_code in break_glass.BREAK_GLASS_ROLES:
            return None
        try:
            break_glass.audit_denial(actor, client_ip(request))
        except (vitals.VitalsDenied, vitals.VitalsUnavailable):
            return _response(_UNAVAILABLE, 503)
    return _response(_DENIED, 403)


def _ended(request, entry=None, status=403):
    """The ended page (10d): no patient identifiers, whatever ended the access."""
    timing = state.timing(entry)
    expired = bool(timing and timing["expired"])
    return render(request, "patients/break_glass/ended.html", {
        "expired": expired, "ended_at": timing["ends"] if expired else None,
    }, status=status)


def _failure(error):
    if isinstance(error, vitals.VitalsDenied):
        return _response(_DENIED, 403)
    if isinstance(error, vitals.VitalsNotFound):
        return _response(_NOT_FOUND, 404)
    return _response(_UNAVAILABLE, 503)


def break_glass_view(*methods):
    """Private-page decorators with the role check first.

    A wrong-role request is refused and recorded even if its CSRF token or method is also wrong.
    CSRF is then enforced for the roles that may use the page.
    """
    allowed = tuple(methods)

    def decorate(view):
        @csrf_protect
        def protected(request, *args, **kwargs):
            state.tidy(request.session)
            return view(request, *args, **kwargs)

        # The middleware's CSRF check is deferred to csrf_protect above, after the role check.
        @csrf_exempt
        @never_cache
        @sensitive_post_parameters()
        def guarded(request, *args, **kwargs):
            request.exception_reporter_filter = PatientSearchExceptionFilter()
            denial = _denial(request)
            if denial is not None:
                return denial
            if request.method not in allowed:
                return HttpResponseNotAllowed(allowed)
            return protected(request, *args, **kwargs)

        guarded.__name__ = view.__name__
        return guarded
    return decorate


@break_glass_view("GET", "HEAD", "POST")
def break_glass_search(request):
    form = PatientSearchForm()
    results = None
    error = None
    status = 200
    if request.method == "POST":
        form = PatientSearchForm(request.POST)
        if form.is_valid():
            try:
                results = patient_service.search_patients(request.user, **form.cleaned_data)
                state.remember_results(request.session, results)
            except patient_service.PatientSearchDenied:
                error, status = _DENIED, 403
            except patient_service.PatientSearchInvalid:
                error, status = "Check the search fields and try again.", 400
            except patient_service.PatientSearchUnavailable:
                error, status = _UNAVAILABLE, 503
        else:
            status = 400
    return render(request, "patients/break_glass/search.html", {
        "form": form, "results": results, "error": error,
        "active_handle": state.current_handle(request.session),
    }, status=status)


@break_glass_view("POST")
def break_glass_select(request):
    try:
        patient_id = forms.IntegerField(min_value=1, max_value=2_147_483_647).clean(request.POST.get("patient_id"))
    except forms.ValidationError:
        return _response(_CHOOSE, 400)
    handle = state.choose(request.session, patient_id)
    if handle is None:
        return _response(_CHOOSE, 400)
    return redirect("patients:break_glass_reason", handle=handle)


@break_glass_view("GET", "HEAD", "POST")
def break_glass_reason(request, handle):
    chosen = state.pending(request.session, handle)
    if chosen is None:
        return _response(_NOT_FOUND, 404)
    form = ReasonForm()
    status = 200
    if request.method == "POST":
        form = ReasonForm(request.POST)
        status = 400
        if form.is_valid():
            try:
                entry_id = break_glass.start_access(
                    request.user, patient_id=chosen["patient_id"], reason=form.cleaned_data["reason"],
                    client_ip=client_ip(request),
                )
                # The hold lives outside the session, so ending it can't be undone by a stale session save.
                break_glass_hold.open_hold(entry_id, request.user.pk)
            except vitals.VitalsInvalid:
                form.add_error("reason", f"Give a reason of at least {break_glass.REASON_MIN} characters.")
            except vitals.VitalsNotFound:
                request.session.pop(state.PENDING, None)
                return _response(_NOT_FOUND, 404)
            except (vitals.VitalsDenied, vitals.VitalsConflict, vitals.VitalsUnavailable) as error:
                return _failure(error)
            else:
                return redirect("patients:break_glass_chart", handle=state.start(request.session, chosen, entry_id))
    return render(request, "patients/break_glass/reason.html", {
        "form": form, "label": chosen["label"], "handle": handle,
        "reason_max": break_glass.REASON_MAX,
    }, status=status)


@break_glass_view("GET", "HEAD")
def break_glass_chart(request, handle):
    entry = state.active(request.session, handle)
    if entry is None:
        # A stale tab after End, or a handle that never existed: neither shows patient data.
        return _ended(request, status=404)
    try:
        if not break_glass_hold.is_open(entry["break_glass_id"], request.user.pk):
            # Ended in another request, even if a stale session save brought the handle back.
            state.end(request.session, handle)
            return _ended(request, entry)
        sections = break_glass.read_chart(
            request.user, patient_id=entry["patient_id"], break_glass_id=entry["break_glass_id"],
            client_ip=client_ip(request),
        )
    except vitals.VitalsDenied:
        # Expired or not this user's: the procedure already wrote its AccessDenied row.
        state.end(request.session, handle)
        return _ended(request, entry)
    except (vitals.VitalsNotFound, vitals.VitalsInvalid, vitals.VitalsConflict, vitals.VitalsUnavailable) as error:
        return _failure(error)
    patient = sections["patient"][0]
    today = timezone.localdate()
    born = patient["DateOfBirth"]
    age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    visits = _notes_by_encounter(sections)
    page = render(request, "patients/break_glass/chart.html", {
        **sections, "patient": patient, "age": age, "handle": handle, "timing": state.timing(entry),
        "notes_by_encounter": visits,
        # The handle here is a break-glass handle: never link it to the ordinary chart tabs.
        "allergies_linkable": False,
        # The procedure returns vitals and visits newest first.
        "latest_vitals": sections["vitals"][0] if sections["vitals"] else None,
        "last_signed": next((visit for visit in visits if visit.get("SignedAt")), None),
    })
    # The hold check and the SQL read use separate connections, so End emergency access can land in between.
    # Look again just before the page leaves and withhold it if the access was ended meanwhile.
    try:
        still_open = break_glass_hold.is_open(entry["break_glass_id"], request.user.pk)
    except vitals.VitalsUnavailable as error:
        return _failure(error)
    if not still_open:
        state.end(request.session, handle)
        return _ended(request, entry)
    return page


def _notes_by_encounter(sections):
    """Attach each visit's addenda and diagnosis codes so the page reads as one entry per visit."""
    visits = []
    for encounter in sections["encounters"]:
        visits.append({
            **encounter,
            "addenda": [a for a in sections["addenda"] if a["EncounterId"] == encounter["EncounterId"]],
            "diagnoses": [d for d in sections["diagnoses"] if d["EncounterId"] == encounter["EncounterId"]],
        })
    return visits


@break_glass_view("POST")
def break_glass_end(request, handle):
    entry = state.active(request.session, handle)
    if entry is None:
        return _ended(request, status=404)
    try:
        break_glass_hold.close_hold(entry["break_glass_id"], request.user.pk)
    except vitals.VitalsUnavailable:
        # Access is not ended, so say so and keep the bar rather than redirect as if it were.
        return render(request, "patients/break_glass/end_failed.html", {
            "handle": handle, "timing": state.timing(entry),
        }, status=503)
    state.end(request.session, handle)
    state.mark_ended(request.session)
    return redirect("patients:break_glass_ended")


@break_glass_view("GET", "HEAD")
def break_glass_ended(request):
    """After End emergency access (10d). Reloading it later shows the generic ended copy."""
    ended_at = state.take_ended(request.session)
    return render(request, "patients/break_glass/ended.html", {
        "ended_by_user": ended_at is not None, "ended_at": ended_at,
    })
