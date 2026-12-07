"""Boundary tests for the adult blood-pressure warning policy."""

from django.test import SimpleTestCase

from clinical.blood_pressure import BloodPressureFlag, high_blood_pressure_flag


class BloodPressureWarningTests(SimpleTestCase):
    def test_highest_category_controls_the_flag(self):
        for pair, expected in (
            ((119, 79), BloodPressureFlag.NO_HIGH_FLAG),
            ((120, 79), BloodPressureFlag.ELEVATED),
            ((129, 79), BloodPressureFlag.ELEVATED),
            ((130, 79), BloodPressureFlag.STAGE_1),
            ((119, 80), BloodPressureFlag.STAGE_1),
            ((139, 89), BloodPressureFlag.STAGE_1),
            ((140, 89), BloodPressureFlag.STAGE_2),
            ((129, 90), BloodPressureFlag.STAGE_2),
            ((180, 120), BloodPressureFlag.STAGE_2),
            ((181, 79), BloodPressureFlag.SEVERE),
            ((140, 121), BloodPressureFlag.SEVERE),
        ):
            with self.subTest(pair=pair):
                self.assertIs(high_blood_pressure_flag(*pair, nonpregnant_adult=True), expected)

    def test_only_the_higher_tiers_require_confirmation(self):
        self.assertEqual(
            [flag for flag in BloodPressureFlag if flag.requires_confirmation],
            [BloodPressureFlag.STAGE_2, BloodPressureFlag.SEVERE],
        )

    def test_requires_a_complete_pair_and_applicable_adult_context(self):
        for systolic, diastolic, applicable in (
            (None, None, True), (150, None, True), (None, 95, True),
            (80, 85, True), (150, 95, None), (150, 95, False),
        ):
            with self.subTest(systolic=systolic, diastolic=diastolic, applicable=applicable):
                self.assertIs(
                    high_blood_pressure_flag(systolic, diastolic, nonpregnant_adult=applicable),
                    BloodPressureFlag.NOT_ASSESSED,
                )
