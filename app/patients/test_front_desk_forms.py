from datetime import date

from django.test import SimpleTestCase

from .front_desk_forms import (
    FrontDeskCheckInForm,
    FrontDeskContactForm,
    FrontDeskInsuranceForm,
    RowVersionField,
    encode_row_version,
)

VERSION = bytes([0, 0, 0, 0, 0, 0, 0x0F, 0xA0])


def contact(**overrides):
    data = {
        "row_version": "0000000000000FA0",
        "address_line1": "1 Synthetic Way",
        "city": "Testville",
        "state_code": "NY",
        "postal_code": "12345",
        "phone": "2025550101",
    }
    data.update(overrides)
    return data


def insurance(**overrides):
    data = {
        "payer_id": "3",
        "member_id": "SYN0001",
        "subscriber_relationship": "Self",
        "coverage_rank": "1",
        "effective_date": "2026-01-01",
        "is_active": "on",
    }
    data.update(overrides)
    return data


class ContactFormTests(SimpleTestCase):
    def errors(self, **overrides):
        form = FrontDeskContactForm(contact(**overrides))
        self.assertFalse(form.is_valid())
        return form.errors

    def test_valid_minimal_contact_maps_optional_fields_to_none(self):
        form = FrontDeskContactForm(contact(address_line2="  ", change_reason=""))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data,
            {
                "row_version": VERSION,
                "address_line1": "1 Synthetic Way",
                "address_line2": None,
                "city": "Testville",
                "state_code": "NY",
                "postal_code": "12345",
                "phone": "2025550101",
                "change_reason": None,
            },
        )

    def test_names_are_not_part_of_the_form(self):
        self.assertFalse({"first_name", "last_name", "middle_name"} & set(FrontDeskContactForm().fields))

    def test_required_fields(self):
        for name in ("row_version", "address_line1", "city", "state_code", "postal_code", "phone"):
            with self.subTest(name=name):
                data = contact()
                del data[name]
                form = FrontDeskContactForm(data)
                self.assertFalse(form.is_valid())
                self.assertEqual(list(form.errors), [name])

    def test_state_is_upper_cased_and_must_be_two_ascii_letters(self):
        form = FrontDeskContactForm(contact(state_code=" ny "))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["state_code"], "NY")
        for bad in ("N", "NYC", "N1", "ß", "ñy", "N Y"):
            with self.subTest(bad=bad):
                self.assertIn("state_code", self.errors(state_code=bad))

    def test_postal_code_accepts_zip_and_zip_plus_four_only(self):
        for good in ("12345", "12345-6789"):
            self.assertTrue(FrontDeskContactForm(contact(postal_code=good)).is_valid(), good)
        for bad in ("1234", "123456", "12345-", "12345-678", "1234a", "12345 6789", "١٢٣٤٥"):
            with self.subTest(bad=bad):
                self.assertIn("postal_code", self.errors(postal_code=bad))

    def test_phone_is_exactly_ten_ascii_digits(self):
        for bad in ("202555010", "20255501011", "202-555-0101", "(202)5550101", "20255501O1", "٢٠٢٥٥٥٠١٠١"):
            with self.subTest(bad=bad):
                self.assertIn("phone", self.errors(phone=bad))

    def test_phone_whitespace_is_trimmed_before_the_digit_check(self):
        form = FrontDeskContactForm(contact(phone="2025550101\n"))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["phone"], "2025550101")

    def test_text_widths_match_the_columns(self):
        for name, limit in (("address_line1", 100), ("address_line2", 100), ("city", 60), ("change_reason", 200)):
            with self.subTest(name=name):
                self.assertTrue(FrontDeskContactForm(contact(**{name: "a" * limit})).is_valid())
                self.assertIn(name, self.errors(**{name: "a" * (limit + 1)}))

    def test_nvarchar_width_counts_utf16_units(self):
        emoji = "\U0001F600"  # two UTF-16 units
        self.assertTrue(FrontDeskContactForm(contact(city=emoji * 30)).is_valid())
        self.assertIn("city", self.errors(city=emoji * 31))
        self.assertTrue(FrontDeskContactForm(contact(city="é" * 60)).is_valid())

    def test_single_line_fields_reject_control_characters(self):
        for name in ("address_line1", "address_line2", "city", "change_reason"):
            for bad in ("a\nb", "a\tb", "a\x7fb"):
                with self.subTest(name=name, bad=bad):
                    self.assertIn(name, self.errors(**{name: bad}))

    def test_errors_do_not_repeat_typed_values(self):
        form = FrontDeskContactForm(contact(phone="SyntheticSecret", row_version="SyntheticSecret"))
        self.assertFalse(form.is_valid())
        self.assertNotIn("SyntheticSecret", str(form.errors.as_data()) + form.errors.as_text())


class RowVersionTests(SimpleTestCase):
    def test_binary_8_round_trips_through_the_form(self):
        for raw in (VERSION, bytes(8), bytes(range(1, 9)), b"\xff" * 8, b"\x00\x01\x02\x03\x04\x05\x06\xff"):
            with self.subTest(raw=raw):
                token = encode_row_version(raw)
                self.assertEqual(len(token), 16)
                form = FrontDeskContactForm(contact(row_version=token))
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data["row_version"], raw)
                self.assertIsInstance(form.cleaned_data["row_version"], bytes)

    def test_driver_buffer_types_encode_the_same(self):
        self.assertEqual(encode_row_version(bytearray(VERSION)), encode_row_version(memoryview(VERSION)))
        self.assertEqual(encode_row_version(VERSION), "0000000000000FA0")

    def test_encode_rejects_wrong_length(self):
        for bad in (b"", bytes(7), bytes(9)):
            with self.assertRaises(ValueError):
                encode_row_version(bad)

    def test_lower_case_hex_is_accepted_and_whitespace_trimmed(self):
        form = FrontDeskContactForm(contact(row_version=" 0000000000000fa0 "))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["row_version"], VERSION)

    def test_malformed_tokens_are_rejected(self):
        for bad in ("", "0", "0000000000000FA", "0000000000000FA00", "0x0000000000000FA0", "000000000000 FA0",
                    "0000000000000FAG", "٠٠٠٠٠٠٠٠٠٠٠٠٠٠٠٠", "0000000000000FA0\n0"):
            with self.subTest(bad=bad):
                form = FrontDeskContactForm(contact(row_version=bad))
                self.assertFalse(form.is_valid())
                self.assertIn("row_version", form.errors)

    def test_initial_bytes_render_as_the_token(self):
        form = FrontDeskContactForm(initial={"row_version": VERSION})
        self.assertIn('value="0000000000000FA0"', str(form["row_version"]))

    def test_field_cleans_empty_to_required_error(self):
        with self.assertRaises(Exception):
            RowVersionField().clean("")


class InsuranceFormTests(SimpleTestCase):
    def errors(self, **overrides):
        form = FrontDeskInsuranceForm(insurance(**overrides))
        self.assertFalse(form.is_valid())
        return form.errors

    def test_valid_add_has_no_insurance_id_and_optional_fields_none(self):
        form = FrontDeskInsuranceForm(insurance())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data,
            {
                "insurance_id": None,
                "payer_id": 3,
                "member_id": "SYN0001",
                "group_number": None,
                "subscriber_relationship": "Self",
                "coverage_rank": 1,
                "effective_date": date(2026, 1, 1),
                "end_date": None,
                "is_active": True,
                "change_reason": None,
            },
        )

    def test_valid_update_with_all_fields(self):
        form = FrontDeskInsuranceForm(
            insurance(
                insurance_id="12", group_number="GRP-9", end_date="2026-12-31", coverage_rank="2",
                subscriber_relationship="Child", change_reason="Plan renewed",
            )
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["insurance_id"], 12)
        self.assertEqual(form.cleaned_data["coverage_rank"], 2)
        self.assertEqual(form.cleaned_data["end_date"], date(2026, 12, 31))

    def test_required_fields(self):
        for name in ("payer_id", "member_id", "subscriber_relationship", "coverage_rank", "effective_date"):
            with self.subTest(name=name):
                data = insurance()
                del data[name]
                form = FrontDeskInsuranceForm(data)
                self.assertFalse(form.is_valid())
                self.assertEqual(list(form.errors), [name])

    def test_member_id_cannot_be_blank_after_trimming(self):
        self.assertIn("member_id", self.errors(member_id="   "))

    def test_ids_are_positive_sql_ints_typed_as_ascii_digits(self):
        for name in ("payer_id", "insurance_id"):
            for bad in ("0", "-1", "1.5", "abc", "2147483648", "+3", "1e3", "٣"):
                with self.subTest(name=name, bad=bad):
                    self.assertIn(name, self.errors(**{name: bad}))
            self.assertTrue(FrontDeskInsuranceForm(insurance(**{name: "2147483647"})).is_valid())

    def test_relationship_and_rank_follow_the_check_constraints(self):
        for good in ("Self", "Spouse", "Child", "Other"):
            self.assertTrue(FrontDeskInsuranceForm(insurance(subscriber_relationship=good)).is_valid(), good)
        for bad in ("self", "Parent", "", "Self "):
            with self.subTest(bad=bad):
                self.assertIn("subscriber_relationship", self.errors(subscriber_relationship=bad))
        for bad in ("0", "3", "primary", "1.0", "-1"):
            with self.subTest(bad=bad):
                self.assertIn("coverage_rank", self.errors(coverage_rank=bad))

    def test_identifier_widths_and_control_characters(self):
        for name in ("member_id", "group_number"):
            with self.subTest(name=name):
                self.assertTrue(FrontDeskInsuranceForm(insurance(**{name: "A" * 30})).is_valid())
                self.assertIn(name, self.errors(**{name: "A" * 31}))
                self.assertTrue(FrontDeskInsuranceForm(insurance(**{name: "Aé1"})).is_valid())
                self.assertIn(name, self.errors(**{name: "A\x00B"}))
        self.assertTrue(FrontDeskInsuranceForm(insurance(change_reason="x" * 200)).is_valid())
        self.assertIn("change_reason", self.errors(change_reason="x" * 201))

    def test_dates_use_iso_format_and_real_calendar_days(self):
        for name in ("effective_date", "end_date"):
            for bad in ("01/01/2026", "2026-02-30", "not a date", "2026-13-01"):
                with self.subTest(name=name, bad=bad):
                    self.assertIn(name, self.errors(**{name: bad}))

    def test_end_date_may_equal_but_not_precede_effective_date(self):
        self.assertTrue(FrontDeskInsuranceForm(insurance(end_date="2026-01-01")).is_valid())
        errors = self.errors(end_date="2025-12-31")
        self.assertEqual(list(errors), ["end_date"])

    def test_date_order_not_checked_when_a_date_is_invalid(self):
        self.assertEqual(list(self.errors(effective_date="bad", end_date="2020-01-01")), ["effective_date"])

    def test_active_flag_has_no_end_date_rule(self):
        # SQL has no constraint tying IsActive to EndDate, so every combination passes.
        for active in ("on", ""):
            for end in ("", "2026-06-30"):
                with self.subTest(active=active, end=end):
                    data = insurance(end_date=end)
                    if active:
                        data["is_active"] = active
                    else:
                        del data["is_active"]
                    form = FrontDeskInsuranceForm(data)
                    self.assertTrue(form.is_valid(), form.errors)
                    self.assertEqual(form.cleaned_data["is_active"], bool(active))

    def test_rank_conflicts_are_left_to_sql(self):
        # The form has no database access, so two active rank-1 plans are valid input here.
        self.assertTrue(FrontDeskInsuranceForm(insurance(coverage_rank="1", is_active="on")).is_valid())


class CheckInFormTests(SimpleTestCase):
    def test_valid_provider_id(self):
        form = FrontDeskCheckInForm({"provider_id": " 42 "})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data, {"provider_id": 42})

    def test_invalid_provider_ids(self):
        for bad in ("", "0", "-5", "abc", "4.2", "2147483648", "٤٢", "4 2"):
            with self.subTest(bad=bad):
                form = FrontDeskCheckInForm({"provider_id": bad})
                self.assertFalse(form.is_valid())
                self.assertEqual(list(form.errors), ["provider_id"])

    def test_form_has_only_the_provider_field(self):
        self.assertEqual(list(FrontDeskCheckInForm().fields), ["provider_id"])
