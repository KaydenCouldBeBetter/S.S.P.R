"""Read the audited queue through the actor's role connection.

Enke might ask who chooses the provider filter. Django sends a boolean, and
SQL matches assigned visits to the verified actor ID.
"""

from django.views.decorators.debug import sensitive_variables

from accounts.models import Role

from .chart_actions import read_sections
from .vitals import VitalsDenied, VitalsInvalid, VitalsUnavailable, _READ_ALIASES, _role_alias

ALIASES = _READ_ALIASES
_SQL = "EXEC api.usp_Worklist_List @ActingUserId = %s, @MineOnly = %s;"
_COLUMNS = (
    "PatientId", "FirstName", "MiddleName", "LastName", "DateOfBirth", "Age", "MRN", "CheckInLocal",
    "MinutesWaiting", "Status", "ProviderName", "ReasonForVisit",
)


@sensitive_variables()
def list_today(actor, *, mine_only=False):
    alias = _role_alias(actor, ALIASES)
    if type(mine_only) is not bool:
        raise VitalsInvalid("Choose a worklist filter.")
    if mine_only and actor.role_code != Role.PROVIDER:
        raise VitalsDenied("This worklist filter is limited to providers.")
    header, rows = read_sections(alias, _SQL, (actor.pk, mine_only), ("PracticeDate",), _COLUMNS)
    if len(header) != 1:
        raise VitalsUnavailable
    return header[0]["PracticeDate"], rows
