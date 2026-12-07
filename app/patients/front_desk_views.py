"""US-09/10 provisional Front Desk workspace over the audited service."""

from django import forms
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import front_desk as desk
from .front_desk_forms import FrontDeskCheckInForm, FrontDeskContactForm, FrontDeskInsuranceForm
from .views import PatientSearchExceptionFilter

_OPERATIONS = {
    "contact": desk.FrontDeskOperation.CONTACT,
    "insurance": desk.FrontDeskOperation.INSURANCE,
    "check_in": desk.FrontDeskOperation.CHECK_IN,
}
_CONTACT_FIELDS = {
    "RowVer": "row_version", "AddressLine1": "address_line1", "AddressLine2": "address_line2",
    "City": "city", "StateCode": "state_code", "PostalCode": "postal_code", "Phone": "phone",
}
_POLICY_FIELDS = {
    "InsuranceId": "insurance_id", "PayerId": "payer_id", "MemberId": "member_id",
    "GroupNumber": "group_number", "SubscriberRelationship": "subscriber_relationship",
    "CoverageRank": "coverage_rank", "EffectiveDate": "effective_date", "EndDate": "end_date",
    "IsActive": "is_active",
}


def _response(message, status):
    return HttpResponse(message, status=status, content_type="text/plain; charset=utf-8")


def _policy_form(form_data, payers, policy=None):
    key = str(policy["InsuranceId"]) if policy else "new"
    initial = {name: policy[column] for column, name in _POLICY_FIELDS.items()} if policy else None
    form = FrontDeskInsuranceForm(form_data, prefix=f"policy-{key}", initial=initial)
    form.fields["payer_id"].widget = forms.Select(choices=[("", "Choose a payer"), *payers])
    return form


def _save(actor, patient, action, form, policy_id):
    patient_id = patient["PatientId"]
    if action == "contact":
        desk.update_contact(
            actor, patient_id=patient_id, first_name=patient["FirstName"],
            middle_name=patient["MiddleName"], last_name=patient["LastName"], **form.cleaned_data,
        )
        return "Contact information saved."
    if action == "insurance":
        if form.cleaned_data["insurance_id"] != policy_id:
            raise desk.FrontDeskInvalid("Choose an insurance policy on this record.")
        desk.save_insurance(actor, patient_id=patient_id, **form.cleaned_data)
        return "Insurance saved."
    desk.check_in(actor, patient_id=patient_id, provider_staff_user_id=form.cleaned_data["provider_id"])
    return "Patient checked in."


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
@csrf_protect
def front_desk_workspace(request, patient_id):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    if not request.user.is_authenticated:
        return redirect_to_login(request.path, reverse("account_login"))

    data = request.POST if request.method == "POST" else None
    action = data.get("action") if data is not None else None
    operation = _OPERATIONS.get(action, desk.FrontDeskOperation.CONTACT)

    try:
        patient = desk.get_patient(request.user, patient_id=patient_id)
        if data is not None and action not in _OPERATIONS:
            return _response("Choose a Front Desk action.", 400)
        payers = [(row["PayerId"], row["PayerName"]) for row in desk.list_payers(request.user)]
        policies = desk.list_insurance(request.user, patient_id=patient_id)
        providers = [
            (row["StaffUserId"], f'{row["LastName"]}, {row["FirstName"]}')
            for row in desk.list_providers(request.user)
        ]

        contact = FrontDeskContactForm(
            data if action == "contact" else None,
            initial={name: patient[column] for column, name in _CONTACT_FIELDS.items()},
        )
        check_in = FrontDeskCheckInForm(data if action == "check_in" else None)
        check_in.fields["provider_id"].widget = forms.Select(choices=[("", "Choose a provider"), *providers])
        selected_policy = data.get("policy") if action == "insurance" else None
        new_policy = _policy_form(data if selected_policy == "new" else None, payers)
        policy_forms = {}
        for policy in policies:
            key = str(policy["InsuranceId"])
            policy_forms[key] = _policy_form(data if selected_policy == key else None, payers, policy)
        status = 200
        if data is not None:
            form = {"contact": contact, "insurance": new_policy, "check_in": check_in}[action]
            policy_id = None
            if action == "insurance" and selected_policy != "new":
                if selected_policy not in policy_forms:
                    return _response("Choose an insurance policy on this record.", 400)
                form = policy_forms[selected_policy]
                policy_id = int(selected_policy)
            status = 400
            if form.is_valid():
                try:
                    confirmation = _save(request.user, patient, action, form, policy_id)
                except desk.FrontDeskInvalid as error:
                    form.add_error(None, str(error))
                except (desk.FrontDeskStale, desk.FrontDeskConflict) as error:
                    form.add_error(None, str(error))
                    status = 409
                else:
                    messages.success(request, confirmation)
                    return redirect("patients:front_desk", patient_id=patient_id)
    except desk.FrontDeskRoleDenied:
        try:
            desk.audit_web_role_denial(request.user, operation)
        except desk.FrontDeskUnavailable:
            return _response("The Front Desk workspace is temporarily unavailable.", 503)
        return _response("You do not have access to this Front Desk operation.", 403)
    except desk.FrontDeskDenied:
        return _response("You do not have access to this Front Desk operation.", 403)
    except desk.FrontDeskNotFound as error:
        return _response(str(error), 404)
    except desk.FrontDeskInvalid as error:
        return _response(str(error), 400)
    except desk.FrontDeskUnavailable:
        return _response("The Front Desk workspace is temporarily unavailable.", 503)

    return render(request, "patients/front_desk.html", {
        "patient": patient,
        "contact": contact,
        "policies": policy_forms.items(),
        "new_policy": new_policy,
        "check_in": check_in,
        "check_in_available": patient["IsActive"] and bool(providers),
    }, status=status)
