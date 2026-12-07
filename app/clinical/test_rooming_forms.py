from django.test import SimpleTestCase

from .rooming_forms import NONPREGNANT, PREGNANT, UNKNOWN, VitalsEntryForm, reading_warnings


class RoomingWarningTests(SimpleTestCase):
    def warnings(self, *, context=PREGNANT, adult=True, **details):
        form = VitalsEntryForm({"pregnancy_context": context, **details})
        self.assertTrue(form.is_valid(), form.errors)
        return reading_warnings(form.cleaned_data, adult=adult)

    def test_pregnancy_uses_either_bp_component_and_includes_exact_boundaries(self):
        for systolic, diastolic, expected in (
            (89, 60, ("warning",)), (90, 60, ()), (139, 89, ()),
            (140, 89, ("warning",)), (139, 90, ("warning",)),
            (159, 109, ("warning",)), (160, 109, ("severe",)), (150, 110, ("severe",)),
        ):
            with self.subTest(systolic=systolic, diastolic=diastolic):
                warnings = self.warnings(systolic_mmhg=systolic, diastolic_mmhg=diastolic)
                self.assertEqual(tuple(warning.severity for warning in warnings), expected)
                self.assertTrue(all(warning.requires_confirmation for warning in warnings))

    def test_other_maternal_thresholds_and_oxygen_context(self):
        self.assertEqual(self.warnings(pulse_bpm=50, temp_f="100.3", spo2_pct=95, room_air_at_sea_level="on"), [])
        self.assertEqual(self.warnings(pulse_bpm=120), [])
        for values in (
            {"pulse_bpm": 49}, {"pulse_bpm": 121}, {"temp_f": "100.4"},
            {"spo2_pct": 94, "room_air_at_sea_level": "on"},
        ):
            with self.subTest(values=values):
                warning, = self.warnings(**values)
                self.assertTrue(warning.requires_confirmation)
        gap, = self.warnings(spo2_pct=94)
        self.assertIn("not assessed", gap.label)
        self.assertFalse(gap.requires_confirmation)

    def test_adult_and_unknown_cannot_receive_maternal_policy(self):
        measurements = {"systolic_mmhg": 130, "diastolic_mmhg": 80, "temp_f": "100.4", "pulse_bpm": 121}
        adult, = self.warnings(context=NONPREGNANT, **measurements)
        self.assertEqual((adult.label, adult.severity), ("Stage 1 BP range", "notice"))
        self.assertFalse(adult.requires_confirmation)
        for context, adult_age in ((UNKNOWN, True), (NONPREGNANT, False)):
            warning, = self.warnings(context=context, adult=adult_age, **measurements)
            self.assertEqual(warning.label, "Blood pressure category not assessed")
        self.assertEqual(self.warnings(weight_lb="143.8", height_in="67.0"), [])

    def test_requires_context_and_rejects_impossible_or_empty_readings(self):
        for data in (
            {"pulse_bpm": 72},
            {"pregnancy_context": PREGNANT},
            {"pregnancy_context": PREGNANT, "pulse_bpm": 251},
            {"pregnancy_context": PREGNANT, "systolic_mmhg": 165},
            {"pregnancy_context": PREGNANT, "systolic_mmhg": 105, "diastolic_mmhg": 110},
        ):
            self.assertFalse(VitalsEntryForm(data).is_valid())
