"""US-19 problem list and diagnosis lookup through the clinical role aliases."""

from django.views.decorators.debug import sensitive_variables

from accounts.models import Role

from .chart_actions import read_sections, saved_id
from .problem_forms import AddProblemForm, DiagnosisSearchForm, EditProblemForm, ResolveProblemForm
from .vitals import VitalsInvalid, _READ_ALIASES, _role_alias, _valid_id

PROVIDER_ALIAS = {Role.PROVIDER: _READ_ALIASES[Role.PROVIDER]}
_LIST = """
EXEC api.usp_Problem_List @ActingUserId = %s, @PatientId = %s;
"""
_LIST_COLUMNS = (
    "ProblemId", "DiagnosisCode", "Description", "Comment", "OnsetDate", "ResolvedDate",
    "Status", "ChangeReason", "LastChangedBy", "LastChangedAtUtc", "RowVer",
)
_SEARCH = """
EXEC api.usp_DiagnosisCode_Search @ActingUserId = %s, @Text = %s;
"""
_SAVE = """
SET NOCOUNT ON;
DECLARE @saved int;
EXEC api.usp_Problem_Save @ActingUserId = %s, @PatientId = %s, @ProblemId = %s,
    @DiagnosisCode = %s, @Comment = %s, @OnsetDate = %s, @ResolvedDate = %s, @Status = %s,
    @ChangeReason = %s, @RowVer = %s, @SavedProblemId = @saved OUTPUT;
SELECT @saved AS SavedProblemId;
"""


@sensitive_variables()
def list_problems(actor, patient_id):
    alias = _role_alias(actor, _READ_ALIASES)
    if not _valid_id(patient_id):
        raise VitalsInvalid
    result, = read_sections(alias, _LIST, (actor.pk, patient_id), _LIST_COLUMNS)
    return result


@sensitive_variables()
def search_diagnoses(actor, term):
    alias = _role_alias(actor, PROVIDER_ALIAS)
    form = DiagnosisSearchForm({"term": term})
    if not form.is_valid():
        raise VitalsInvalid
    result, = read_sections(alias, _SEARCH, (actor.pk, form.cleaned_data["term"]), ("Code", "Description", "Category"))
    return result


@sensitive_variables()
def save_problem(actor, patient_id, form, *, record=None):
    alias = _role_alias(actor, PROVIDER_ALIAS)
    if not _valid_id(patient_id) or not form.is_bound or not form.is_valid():
        raise VitalsInvalid
    data = form.cleaned_data
    if isinstance(form, AddProblemForm) and record is None:
        args = (None, data["diagnosis_code"], data["comment"], data["onset_date"], None, "Active", None, None)
    elif record and _valid_id(record["ProblemId"]):
        if isinstance(form, EditProblemForm):
            args = (
                record["ProblemId"], record["DiagnosisCode"], data["comment"], data["onset_date"],
                None, "Active", None, data["row_version"],
            )
        elif isinstance(form, ResolveProblemForm):
            args = (
                record["ProblemId"], record["DiagnosisCode"], record["Comment"], record["OnsetDate"],
                data["resolved_date"], "Resolved", data["change_reason"], data["row_version"],
            )
        else:
            raise VitalsInvalid
    else:
        raise VitalsInvalid
    return saved_id(alias, _SAVE, (actor.pk, patient_id, *args), "SavedProblemId")
