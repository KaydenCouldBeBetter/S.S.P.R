"""Validate rooming measurements and select their warning policy."""

from dataclasses import dataclass
from decimal import Decimal

from django import forms

from . import intake, vitals
from .blood_pressure import BloodPressureFlag, high_blood_pressure_flag
from .list_forms import ClinicalText

PREGNANT = "pregnant"
NONPREGNANT = "nonpregnant"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class ReadingWarning:
    label: str
    severity: str
    requires_confirmation: bool = True
    # Display only (spec 08 §9.4, 06b): the row the warning belongs to and the one-word badge beside it.
    measure: str = ""
    word: str = "Check"


def reading_warnings(values, *, adult):
    """Apply one policy to the reading using staff-entered context."""
    systolic = values["systolic_mmhg"]
    diastolic = values["diastolic_mmhg"]
    warnings = []
    if values["pregnancy_context"] == PREGNANT:
        if systolic is not None:
            if systolic >= 160 or diastolic >= 110:
                warnings.append(ReadingWarning(
                    "Severe-range blood pressure in pregnancy", "severe", measure="bp", word="High",
                ))
            elif systolic >= 140 or diastolic >= 90:
                warnings.append(ReadingWarning(
                    "High blood pressure in pregnancy", "warning", measure="bp", word="High",
                ))
            elif systolic < 90:
                warnings.append(ReadingWarning(
                    "Systolic blood pressure below the maternal warning limit", "warning", measure="bp", word="Low",
                ))
        pulse = values["pulse_bpm"]
        if pulse is not None and (pulse < 50 or pulse > 120):
            warnings.append(ReadingWarning(
                "Pulse outside the maternal warning limits", "warning",
                measure="pulse", word="Low" if pulse < 50 else "High",
            ))
        temperature = values["temp_f"]
        if temperature is not None and temperature >= Decimal("100.4"):
            warnings.append(ReadingWarning(
                "Temperature at or above the maternal fever threshold", "warning", measure="temp", word="High",
            ))
        saturation = values["spo2_pct"]
        if saturation is not None:
            if not values["room_air_at_sea_level"]:
                warnings.append(ReadingWarning(
                    "Oxygen saturation threshold not assessed", "notice", False, measure="spo2",
                ))
            elif saturation < 95:
                warnings.append(ReadingWarning(
                    "Oxygen saturation below the maternal warning limit", "warning", measure="spo2", word="Low",
                ))
    elif systolic is not None:
        flag = high_blood_pressure_flag(
            systolic, diastolic, nonpregnant_adult=adult and values["pregnancy_context"] == NONPREGNANT,
        )
        if flag != BloodPressureFlag.NO_HIGH_FLAG:
            severity = "notice"
            if flag == BloodPressureFlag.SEVERE:
                severity = "severe"
            elif flag == BloodPressureFlag.STAGE_2:
                severity = "warning"
            label = "Blood pressure category not assessed" if flag == BloodPressureFlag.NOT_ASSESSED else flag.label
            warnings.append(ReadingWarning(
                label, severity, flag.requires_confirmation, measure="bp",
                word="Check" if flag == BloodPressureFlag.NOT_ASSESSED else "High",
            ))
    return warnings


class VitalsEntryForm(forms.Form):
    systolic_mmhg = forms.IntegerField(label="Systolic BP (mmHg)", min_value=50, max_value=300, required=False)
    diastolic_mmhg = forms.IntegerField(label="Diastolic BP (mmHg)", min_value=20, max_value=200, required=False)
    pulse_bpm = forms.IntegerField(label="Pulse (beats/min)", min_value=20, max_value=250, required=False)
    temp_f = forms.DecimalField(label="Temperature (°F)", min_value=90, max_value=110, decimal_places=1, required=False)
    weight_lb = forms.DecimalField(label="Weight (lb)", min_value=1, max_value=1000, decimal_places=1, required=False)
    height_in = forms.DecimalField(label="Height (in)", min_value=10, max_value=96, decimal_places=1, required=False)
    spo2_pct = forms.IntegerField(label="SpO₂ (%)", min_value=50, max_value=100, required=False)
    # Spec 08 §9.4 (Kayden's decision). Ranges proposed in the PR: 4-60 breaths/min, pain 0-10.
    resp_rate_per_min = forms.IntegerField(
        label="Respiratory rate (breaths/min)", min_value=4, max_value=60, required=False,
    )
    pain_score = forms.IntegerField(
        label="Pain (0-10)", min_value=0, max_value=10, required=False,
        help_text="0 is no pain; 10 is the worst pain the patient can imagine.",
    )
    position = forms.ChoiceField(
        label="Position", required=False,
        choices=(("", "Not recorded"), ("Sitting", "Sitting"), ("Standing", "Standing"), ("Lying", "Lying")),
    )
    vitals_note = ClinicalText(
        label="Note", max_length=vitals.VITALS_NOTE_LIMIT, required=False,
        help_text="Optional, up to 200 characters. For example: left arm, large cuff.",
    )
    pregnancy_context = forms.ChoiceField(
        label="Pregnancy context",
        choices=(
            ("", "Choose a context"),
            (PREGNANT, "Currently pregnant"),
            (NONPREGNANT, "Neither pregnant nor receiving postpartum care"),
            (UNKNOWN, "Unknown or other (including postpartum care)"),
        ),
        help_text="Select the context for these measurements.",
    )
    room_air_at_sea_level = forms.BooleanField(label="SpO₂ was measured on room air at sea level", required=False)

    measurement_names = (
        "systolic_mmhg", "diastolic_mmhg", "pulse_bpm", "temp_f", "weight_lb", "height_in", "spo2_pct",
        "resp_rate_per_min", "pain_score",
    )
    # Saved with the measurements but never enough on their own.
    detail_names = ("position", "vitals_note")

    def clean(self):
        values = super().clean()
        if self.errors:
            return values
        systolic = values["systolic_mmhg"]
        diastolic = values["diastolic_mmhg"]
        if (systolic is None) != (diastolic is None) or (systolic is not None and systolic <= diastolic):
            # On the systolic field, so the error summary links to the blood pressure inputs.
            self.add_error("systolic_mmhg", "Enter both blood pressure values with systolic greater than diastolic.")
            return values
        if all(values[name] is None for name in self.measurement_names):
            raise forms.ValidationError("Enter at least one measurement.")
        return values

    def measurements(self):
        values = {name: self.cleaned_data[name] for name in self.measurement_names}
        values.update({name: self.cleaned_data[name] or None for name in self.detail_names})
        return values


class MarkErrorForm(forms.Form):
    vitals_id = forms.IntegerField(min_value=1, max_value=2_147_483_647, widget=forms.HiddenInput)
    reason = forms.CharField(max_length=200, label="Reason")


class IntakeForm(forms.Form):
    """Preserve the period token separately from the optional intake answers."""

    encounter_id = forms.IntegerField(min_value=1, max_value=2_147_483_647, widget=forms.HiddenInput)
    row_version = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        # Its own ids: the vitals form on the same page has an Encounter field too (id_encounter_id).
        kwargs.setdefault("auto_id", "id_intake_%s")
        super().__init__(*args, **kwargs)

    chief_complaint = ClinicalText(
        label="Chief complaint", max_length=intake.CHIEF_COMPLAINT_LIMIT, help_text="In the patient’s words",
    )
    intake_notes = ClinicalText(
        label="Intake notes (optional)", max_length=intake.INTAKE_NOTES_LIMIT, required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def clean_row_version(self):
        try:
            return intake.clean_version(self.cleaned_data["row_version"])
        except vitals.VitalsInvalid:
            raise forms.ValidationError("Reload the encounter before saving intake.") from None
