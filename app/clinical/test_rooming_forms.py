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


class VitalsCheckDisplayTests(SimpleTestCase):
    """The 06b check table (spec 08 §9.4): each warning sits on its own row, beside today's value."""

    def test_each_warning_names_its_measure_and_word(self):
        form = VitalsEntryForm({
            "pregnancy_context": PREGNANT, "systolic_mmhg": 160, "diastolic_mmhg": 89, "pulse_bpm": 45,
            "temp_f": "100.4", "spo2_pct": 94, "room_air_at_sea_level": "on",
        })
        self.assertTrue(form.is_valid(), form.errors)
        found = {(warning.measure, warning.word) for warning in reading_warnings(form.cleaned_data, adult=True)}
        self.assertEqual(found, {("bp", "High"), ("pulse", "Low"), ("temp", "High"), ("spo2", "Low")})

    def test_check_rows_compare_with_the_newest_active_reading(self):
        from datetime import datetime
        from decimal import Decimal

        from .rooming_views import _check_rows, _last_readings

        def reading(day, status="Active", **values):
            row = dict.fromkeys(
                ("SystolicMmHg", "DiastolicMmHg", "PulseBpm", "TempF", "WeightLb", "HeightIn", "SpO2Pct",
                 "RespRatePerMin", "PainScore"),
            )
            return {**row, **values, "TakenAt": datetime(2026, 10, day, 9), "Status": status}

        readings = [
            reading(19, SystolicMmHg=127, DiastolicMmHg=83, WeightLb=Decimal("177.7")),
            reading(20, "EnteredInError", SystolicMmHg=200, DiastolicMmHg=100),
            reading(2, WeightLb=Decimal("180.0"), HeightIn=Decimal("63.1")),
        ]
        last = _last_readings(readings)
        self.assertEqual(last["last_reading"]["TakenAt"].day, 19)
        self.assertEqual(last["last_values"]["WeightLb"]["value"], Decimal("177.7"))
        self.assertEqual(last["last_values"]["HeightIn"]["taken_at"].day, 2)

        form = VitalsEntryForm({
            "pregnancy_context": NONPREGNANT, "systolic_mmhg": 142, "diastolic_mmhg": 88, "pulse_bpm": 72,
        })
        self.assertTrue(form.is_valid(), form.errors)
        warnings = reading_warnings(form.cleaned_data, adult=True)
        rows = _check_rows(form.cleaned_data, warnings, last["last_reading"])
        self.assertEqual([row["label"] for row in rows], ["Blood pressure", "Pulse"])
        self.assertEqual((rows[0]["today"], rows[0]["last"]), ("142/88 mmHg", "127/83 mmHg"))
        self.assertEqual([(tone, word) for tone, word, _ in rows[0]["badges"]], [("warning", "High")])
        self.assertEqual((rows[1]["today"], rows[1]["last"], rows[1]["badges"]), ("72 beats/min", "", []))


class VitalsDetailFormTests(SimpleTestCase):
    """Respiratory rate, pain, position and the note (spec 08 §9.4)."""

    def test_pain_alone_is_a_measurement_and_zero_counts(self):
        form = VitalsEntryForm({"pregnancy_context": NONPREGNANT, "pain_score": 0, "position": "Lying"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.measurements()["pain_score"], 0)
        self.assertEqual(form.measurements()["position"], "Lying")

    def test_position_or_note_alone_is_not_enough(self):
        form = VitalsEntryForm({"pregnancy_context": NONPREGNANT, "position": "Sitting", "vitals_note": "Synthetic"})
        self.assertFalse(form.is_valid())
        self.assertIn("Enter at least one measurement.", form.non_field_errors())

    def test_ranges_and_blank_details(self):
        for field, value in (("resp_rate_per_min", 3), ("resp_rate_per_min", 61), ("pain_score", 11)):
            with self.subTest(field=field, value=value):
                form = VitalsEntryForm({"pregnancy_context": NONPREGNANT, field: value})
                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)
        form = VitalsEntryForm({"pregnancy_context": NONPREGNANT, "resp_rate_per_min": 16})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.measurements()["position"])
        self.assertIsNone(form.measurements()["vitals_note"])
