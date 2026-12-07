"""High-BP flags for a measured reading in a nonpregnant adult."""

from django.db.models import TextChoices


class BloodPressureFlag(TextChoices):
    NOT_ASSESSED = "not_assessed", "Adult BP category not assessed"
    NO_HIGH_FLAG = "no_high_flag", "No high-BP flag"
    ELEVATED = "elevated", "Elevated BP range"
    STAGE_1 = "stage_1", "Stage 1 BP range"
    STAGE_2 = "stage_2", "Stage 2 BP range"
    SEVERE = "severe", "Severe BP range"

    @property
    def requires_confirmation(self):
        """The rooming workflow asks staff to recheck the higher tiers."""
        return self in (BloodPressureFlag.STAGE_2, BloodPressureFlag.SEVERE)


def high_blood_pressure_flag(systolic_mmhg, diastolic_mmhg, *, nonpregnant_adult):
    """Classify a validated pair using the 2025 AHA/ACC adult BP categories.

    Apply the higher of the systolic and diastolic categories. This flag
    describes one reading and assesses only elevation.
    """
    if (
        nonpregnant_adult is not True
        or type(systolic_mmhg) is not int
        or type(diastolic_mmhg) is not int
        or systolic_mmhg <= diastolic_mmhg
    ):
        return BloodPressureFlag.NOT_ASSESSED
    if systolic_mmhg > 180 or diastolic_mmhg > 120:
        return BloodPressureFlag.SEVERE
    if systolic_mmhg >= 140 or diastolic_mmhg >= 90:
        return BloodPressureFlag.STAGE_2
    if systolic_mmhg >= 130 or diastolic_mmhg >= 80:
        return BloodPressureFlag.STAGE_1
    if systolic_mmhg >= 120:
        return BloodPressureFlag.ELEVATED
    return BloodPressureFlag.NO_HIGH_FLAG
