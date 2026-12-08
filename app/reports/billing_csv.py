"""The RPT-3 billing CSV, built from the rows of the same audited procedure call (US-23)."""

import csv
import io

from django.http import HttpResponse
from django.utils.cache import add_never_cache_headers

COLUMNS = (
    ("Visit date", "VisitDate"),
    ("Encounter", "EncounterId"),
    ("Last name", "LastName"),
    ("First name", "FirstName"),
    ("Date of birth", "DateOfBirth"),
    ("Primary payer", "PrimaryPayer"),
    ("Primary member ID", "PrimaryMemberId"),
    ("Primary group", "PrimaryGroup"),
    ("Secondary payer", "SecondaryPayer"),
    ("Secondary member ID", "SecondaryMemberId"),
    ("Provider", "Provider"),
    ("Diagnosis codes", "DiagnosisCodes"),
    ("Signed", "IsSigned"),
)
# A spreadsheet treats a cell starting with one of these as a formula (CWE-1236), and some
# spreadsheets skip leading whitespace before deciding.
_FORMULA_MARKERS = ("=", "+", "-", "@", "\t", "\r")


def _starts_like_formula(text):
    """True when a marker comes first, or first after other leading whitespace."""
    for char in text:
        if char in _FORMULA_MARKERS:
            return True
        if not char.isspace():
            return False
    return False


def safe_cell(value):
    """Render one value as text that a spreadsheet will not evaluate."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if hasattr(value, "isoformat"):
        return value.isoformat()
    text = str(value)
    if _starts_like_formula(text):
        # Keep the original text, including its whitespace, after one apostrophe.
        return "'" + text
    return text


def billing_csv_response(rows, *, from_date, to_date):
    """Return the rows as a private, uncached attachment. The file name carries dates only."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([label for label, _ in COLUMNS])
    for row in rows:
        writer.writerow([safe_cell(row[key]) for _, key in COLUMNS])

    if from_date is None or to_date is None:
        name = "billing-encounters"
    elif from_date == to_date:
        name = f"billing-encounters-{from_date.isoformat()}"
    else:
        name = f"billing-encounters-{from_date.isoformat()}-to-{to_date.isoformat()}"
    response = HttpResponse(buffer.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{name}.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    add_never_cache_headers(response)
    return response
