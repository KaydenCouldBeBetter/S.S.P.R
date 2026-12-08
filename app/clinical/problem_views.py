"""Problem list pages, lookup and patient-scoped edits."""

from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from patients.views import PatientSearchExceptionFilter

from . import chart, chart_actions, problems
from .chart_views import chart_context
from .list_forms import RecordSelection
from .problem_forms import AddProblemForm, DiagnosisSearchForm, DiagnosisSelection, EditProblemForm, ResolveProblemForm
from .vitals import VitalsConflict, VitalsInvalid


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_variables()
def problem_list(request, handle):
    request.exception_reporter_filter = PatientSearchExceptionFilter()
    action = request.POST.get("action") if request.method == "POST" else None
    roles = chart.CHART_ROLES if action is None else problems.PROVIDER_ALIAS
    patient_id, denial = chart_actions.selected(request, handle, roles, "Problem")
    if denial is not None:
        return denial
    try:
        return _workspace(request, handle, patient_id, action)
    except chart_actions.FAILURES as error:
        return chart_actions.failure(error)


@sensitive_variables()
def _workspace(request, handle, patient_id, action):
    actor = request.user
    status = 200
    context = {
        "can_write": actor.role_code in problems.PROVIDER_ALIAS,
        "search_form": DiagnosisSearchForm(),
    }
    if action == "lookup":
        search = DiagnosisSearchForm(request.POST)
        context["search_form"] = search
        if search.is_valid():
            diagnoses = problems.search_diagnoses(actor, search.cleaned_data["term"])
            context["add_form"] = AddProblemForm(diagnoses=diagnoses) if diagnoses else None
        else:
            status = 400
        context["searched"] = True
    elif action == "add":
        selection = DiagnosisSelection(request.POST)
        if selection.is_valid():
            code = selection.cleaned_data["diagnosis_code"]
            diagnoses = [row for row in problems.search_diagnoses(actor, code) if row["Code"] == code]
        else:
            search = DiagnosisSearchForm({"term": request.POST.get("lookup_term")})
            diagnoses = problems.search_diagnoses(actor, search.cleaned_data["term"]) if search.is_valid() else []
            if search.is_valid():
                context["search_form"] = search
        form = AddProblemForm(request.POST, diagnoses=diagnoses)
        if form.is_valid():
            problems.save_problem(actor, patient_id, form)
            return redirect("patients:problems", handle=handle)
        context["add_form"] = form
        status = 400
    elif action not in (None, "edit", "resolve", "save_edit", "save_resolution"):
        raise VitalsInvalid

    record_id = None
    if action in ("edit", "resolve", "save_edit", "save_resolution"):
        selection = RecordSelection(request.POST)
        if not selection.is_valid():
            raise VitalsInvalid
        record_id = selection.cleaned_data["record_id"]

    rows = problems.list_problems(actor, patient_id)
    if record_id is not None:
        record = next((row for row in rows if row["ProblemId"] == record_id), None)
        if record is None:
            return chart_actions.refuse(actor, "Problem", status=404, message="The selected problem was not found.")
        if record["Status"] != "Active":
            raise VitalsConflict

        form, submit = _edit_form(request, action, record)
        if form.is_bound:
            if form.is_valid():
                problems.save_problem(actor, patient_id, form, record=record)
                return redirect("patients:problems", handle=handle)
            status = 400
        context.update(record=record, edit_form=form, submit=submit)

    projection = chart.read_chart(actor, patient_id=patient_id)
    return render(request, "patients/chart/problems_workspace.html", {
        **chart_context(request, handle, "problems", projection),
        **context,
        "active": [row for row in rows if row["Status"] == "Active"],
        "history": [row for row in rows if row["Status"] != "Active"],
    }, status=status)


@sensitive_variables()
def _edit_form(request, action, record):
    initial = {"row_version": bytes(record["RowVer"]).hex()}
    if action in ("resolve", "save_resolution"):
        data = request.POST if action == "save_resolution" else None
        return ResolveProblemForm(data, initial=initial, onset_date=record["OnsetDate"]), "save_resolution"
    initial.update({"onset_date": record["OnsetDate"], "comment": record["Comment"]})
    data = request.POST if action == "save_edit" else None
    return EditProblemForm(data, initial=initial), "save_edit"
