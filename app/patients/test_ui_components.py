"""Design-system components (spec 08 §4): field markup, error summary and badges."""

from django import forms
from django.template import Context, Template
from django.test import SimpleTestCase


class _VitalsForm(forms.Form):
    systolic = forms.IntegerField(label="Systolic", min_value=50, max_value=260, help_text="mmHg")
    confirmed = forms.BooleanField(label="Measured on room air", required=False)
    row_version = forms.CharField(widget=forms.HiddenInput, required=False)

    def clean(self):
        raise forms.ValidationError("Whole-form problem")


def render(source, **context):
    return Template("{% load sspr_ui %}" + source).render(Context(context))


class FieldTemplateTests(SimpleTestCase):
    def test_field_has_label_hint_input_and_linked_error(self):
        form = _VitalsForm(data={"systolic": "979"})
        form.is_valid()
        html = str(form["systolic"].as_field_group())
        self.assertInHTML('<label for="id_systolic">Systolic</label>', html)
        self.assertIn('<p class="hint" id="id_systolic_helptext">mmHg</p>', html)
        self.assertIn('aria-invalid="true"', html)
        self.assertIn('aria-describedby="id_systolic_helptext id_systolic_error"', html)
        self.assertIn('id="id_systolic_error"', html)
        self.assertLess(html.index("hint"), html.index("<input"))
        self.assertLess(html.index("<input"), html.index("errorlist"))

    def test_checkbox_comes_before_its_label(self):
        html = str(_VitalsForm()["confirmed"].as_field_group())
        self.assertIn('class="field field-check"', html)
        self.assertLess(html.index('type="checkbox"'), html.index("<label"))


class ErrorSummaryTests(SimpleTestCase):
    def test_lists_field_and_form_errors_with_links(self):
        form = _VitalsForm(data={"systolic": "979"})
        form.is_valid()
        html = render("{% error_summary %}", form=form)
        self.assertIn("2 values need fixing before you can continue:", html)
        self.assertIn('<a href="#id_systolic">Systolic: ', html)
        # A whole-form error links to the form's first visible field, so a refused form always has a summary.
        self.assertIn('<a href="#id_systolic">Whole-form problem</a>', html)
        self.assertIn('id="error-summary" tabindex="-1"', html)

    def test_counts_values_in_the_plural(self):
        class Two(forms.Form):
            a = forms.IntegerField()
            b = forms.IntegerField()
        form = Two(data={})
        form.is_valid()
        self.assertIn("2 values need fixing", render("{% error_summary %}", form=form))

    def test_unvalidated_and_valid_forms_render_nothing(self):
        bound = _VitalsForm(data={"systolic": "979"})
        self.assertEqual(render("{% error_summary %}", form=bound).strip(), "")
        self.assertIsNone(bound._errors, "rendering must not run validation")
        self.assertEqual(render("{% error_summary %}", form=_VitalsForm()).strip(), "")


class BadgeTests(SimpleTestCase):
    def test_tone_icon_and_word(self):
        cases = {"success": "check", "info": "clock", "warning": "alert", "critical": "alert", "neutral": "pending"}
        for tone, icon in cases.items():
            with self.subTest(tone=tone):
                html = render('{% badge tone "Signed" %}', tone=tone)
                self.assertIn(f'class="badge tone-{tone}"', html)
                self.assertIn(f'href="#i-{icon}"', html)
                self.assertIn("Signed", html)

    def test_unknown_tone_is_neutral_and_text_is_escaped(self):
        html = render('{% badge "purple" text ", long wait" %}', text="<b>x</b>")
        self.assertIn("tone-neutral", html)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", html)
        self.assertIn('<span class="visually-hidden">, long wait</span>', html)


class LocalTimeTests(SimpleTestCase):
    def test_epoch_and_datetimes_render_a_labelled_utc_fallback(self):
        html = render("{% local_time moment %}", moment=1765460400)   # 2025-12-11 13:40 UTC
        self.assertEqual(html, '<time datetime="2025-12-11T13:40:00+00:00" data-local-time="1765460400">13:40 UTC</time>')
        from datetime import datetime
        self.assertIn("13:40 UTC", render("{% local_time moment %}", moment=datetime(2025, 12, 11, 13, 40)))
        self.assertEqual(render("{% local_time moment %}", moment=None), "")

    def test_hours_minutes(self):
        self.assertEqual(render("{{ 232|hours_minutes }}"), "3 h 52 min")
        self.assertEqual(render("{{ 52|hours_minutes }}"), "52 min")
        self.assertEqual(render("{{ -5|hours_minutes }}"), "0 min")


class EmergencyTimingTests(SimpleTestCase):
    def test_timing_counts_down_from_four_hours(self):
        from clinical import break_glass_session as state
        entry = {"started": 1000.0}
        self.assertEqual(state.timing(entry, now=1000.0 + 8 * 60)["minutes_left"], 232)
        self.assertFalse(state.timing(entry, now=1000.0 + 8 * 60)["expired"])
        self.assertTrue(state.timing(entry, now=1000.0 + state.EMERGENCY_SECONDS)["expired"])
        self.assertIsNone(state.timing({"handle": "x"}))

    def test_the_ended_slot_is_read_once(self):
        from clinical import break_glass_session as state
        session = {}
        state.mark_ended(session)
        self.assertIsInstance(state.take_ended(session), float)
        self.assertIsNone(state.take_ended(session))


class AccessDeniedPageTests(SimpleTestCase):
    """A signed-in user's plain-text 403 becomes the shell page (spec 08 §9.7) and keeps its headers."""

    def respond(self, role, view_name="patients:chart_summary", namespace="patients"):
        from types import SimpleNamespace
        from django.contrib.sessions.backends.signed_cookies import SessionStore
        from django.http import HttpResponse
        from django.test import RequestFactory
        from django.utils.cache import add_never_cache_headers
        from accounts.error_pages import AccessDeniedPageMiddleware
        from accounts.models import StaffUser

        request = RequestFactory().get("/patients/chart/abcdefghijklmnopqrstuvwx/")
        request.user = StaffUser(id=3, username="synthetic_user", role_code=role, first_name="Synthetic")
        request.session = SessionStore()
        request.resolver_match = SimpleNamespace(view_name=view_name, namespace=namespace)
        refused = HttpResponse("You do not have access to this chart.", status=403, content_type="text/plain")
        add_never_cache_headers(refused)
        return AccessDeniedPageMiddleware(lambda r: refused).process_response(request, refused)

    def test_page_keeps_the_reason_role_and_cache_policy_without_echoing_the_url(self):
        from accounts.models import Role
        response = self.respond(Role.FRONT_DESK)
        self.assertContains(response, "You don't have access to this page", status_code=403)
        self.assertContains(response, "You do not have access to this chart.", status_code=403)
        self.assertContains(response, "Your role is Front Desk.", status_code=403)
        self.assertContains(response, "Error reference: 403-", status_code=403)
        self.assertNotContains(response, "abcdefghijklmnopqrstuvwx", status_code=403)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(response["Content-Type"].startswith("text/html"))
        self.assertNotContains(response, "Use emergency access", status_code=403)

    def test_nurse_on_a_chart_is_offered_emergency_access_but_not_on_break_glass_pages(self):
        from accounts.models import Role
        self.assertContains(self.respond(Role.NURSE), "Use emergency access", status_code=403)
        self.assertNotContains(self.respond(Role.NURSE, "patients:break_glass"), "Use emergency access", status_code=403)
        self.assertNotContains(self.respond(Role.NURSE, "reports:index", "reports"), "Use emergency access", status_code=403)
        self.assertNotContains(self.respond(Role.NURSE, "patients:front_desk"), "Use emergency access", status_code=403)
        self.assertNotContains(self.respond(Role.MEDICAL_ASSISTANT, "patients:register"), "Use emergency access", status_code=403)


class AllergyStateTests(SimpleTestCase):
    """Spec 08 §6: the exact allergy states. "No known" and "not recorded" never look alike."""

    def allergy(self, allergen, reaction, severity, allergy_id=1):
        return {"AllergyId": allergy_id, "Allergen": allergen, "AllergenType": "Drug", "Reaction": reaction, "Severity": severity}

    def line(self, allergies, review=None, **context):
        return render("{% allergy_line allergies review %}", allergies=allergies, review=review, **context)

    def test_not_recorded_is_a_warning_and_no_known_is_neutral_with_a_check(self):
        missing = self.line([])
        self.assertIn('class="badge tone-warning"', missing)
        self.assertIn("Allergies not recorded", missing)
        self.assertNotIn("No known allergies", missing)
        from datetime import datetime
        stamp = {"ReviewedAtUtc": datetime(2026, 8, 22), "ReviewedBy": "Synthetic Nurse"}
        # Without the ChangedSinceReview flag the review doesn't count as a confirmation (fails safe).
        self.assertNotIn("No known allergies", self.line([], stamp))
        known = self.line([], {**stamp, "ChangedSinceReview": False})
        self.assertIn('class="badge tone-neutral"', known)
        self.assertIn('href="#i-check"', known)
        self.assertIn("No known allergies", known)
        self.assertIn("reviewed Aug 22, 2026", known)
        self.assertNotIn("not recorded", known)

    def test_severity_is_shown_in_words_not_only_by_colour(self):
        # WCAG 1.4.1 (sweep CC-01): red and amber badges must also differ in visible text.
        html = self.line([self.allergy("Penicillin", "Hives", "Severe"), self.allergy("Latex", "Rash", "Mild", 2)])
        self.assertIn("Penicillin · hives · severe", html)
        self.assertIn("Latex · rash · mild", html)

    def test_review_older_than_an_allergy_change_is_not_a_confirmation(self):
        from datetime import datetime, timedelta
        from clinical.clinical_lists import changed_since_review
        reviewed = datetime(2026, 12, 1, 9, 0, 0)
        stale = {"ReviewedAtUtc": reviewed, "ReviewedBy": "Synthetic Nurse", "ChangedSinceReview": True}
        html = self.line([], stale)
        self.assertIn('class="badge tone-warning"', html)
        self.assertIn("No active allergies, not confirmed", html)
        self.assertIn("list changed after the Dec 1, 2026 review", html)
        self.assertNotIn("No known allergies", html)
        self.assertNotIn("tone-neutral", html)
        # The Allergies tab works it out from the rows' last change; within a second counts as after.
        rows = [{"LastChangedAtUtc": reviewed + timedelta(days=4)}]
        self.assertTrue(changed_since_review(rows, reviewed))
        self.assertTrue(changed_since_review([{"LastChangedAtUtc": reviewed}], reviewed))
        self.assertFalse(changed_since_review([{"LastChangedAtUtc": reviewed - timedelta(days=4)}], reviewed))
        self.assertFalse(changed_since_review([], reviewed))

    def test_most_severe_first_critical_for_severe_or_anaphylaxis(self):
        from patients.templatetags.sspr_ui import allergy_view
        view = allergy_view([self.allergy("Latex", "Rash", "Moderate"), self.allergy("Shellfish", "Hives", "Severe"),
                             self.allergy("Pollen", "Anaphylaxis", "Mild")])
        self.assertEqual([item["row"]["Allergen"] for item in view["items"]], ["Shellfish", "Pollen", "Latex"])
        self.assertEqual([item["critical"] for item in view["items"]], [True, True, False])
        self.assertEqual(view["more"], 0)

    def test_more_than_three_shows_two_and_a_link_to_the_tab(self):
        rows = [self.allergy(f"Allergen {n}", "Hives", "Mild", n) for n in range(5)]
        html = self.line(rows, handle="abcdefghijklmnopqrstuvwx")
        self.assertEqual(html.count('class="badge'), 2)
        self.assertIn("+3 more", html)
        self.assertIn("/allergies/", html)
        no_link = self.line(rows, handle="abcdefghijklmnopqrstuvwx", allergies_linkable=False)
        self.assertIn("+3 more, listed below", no_link)
        self.assertNotIn("href=\"/", no_link)

    def test_severity_conflict_links_to_the_exact_entry(self):
        html = self.line([self.allergy("Pollen", "Anaphylaxis", "Mild", 42)], handle="abcdefghijklmnopqrstuvwx")
        self.assertIn("Severity conflict: Pollen recorded as anaphylaxis but marked mild.", html)
        self.assertIn("#allergy-42", html)
        self.assertIn("Review Pollen allergy", html)
        self.assertNotIn("Severity conflict", self.line([self.allergy("Pollen", "Anaphylaxis", "Severe")]))
        self.assertEqual(render("{{ row|allergy_conflict }}", row=self.allergy("Pollen", "anaphylactic shock", "Moderate")), "True")


class SearchDisplayTests(SimpleTestCase):
    """Patient search formatting helpers (spec 08 §9.8)."""

    def test_phone_display_formats_ten_digits_only(self):
        from patients.templatetags.sspr_ui import phone_display
        self.assertEqual(phone_display("2025550101"), "(202) 555-0101")
        self.assertEqual(phone_display("555"), "555")
        self.assertEqual(phone_display(None), "")

    def test_similar_names_ignores_case(self):
        from patients.templatetags.sspr_ui import has_similar_names
        self.assertTrue(has_similar_names([{"LastName": "Tucker"}, {"LastName": "TUCKER"}]))
        self.assertFalse(has_similar_names([{"LastName": "Tucker"}, {"LastName": "Reyes"}]))
        self.assertFalse(has_similar_names(None))

    def test_age_counts_whole_years(self):
        from datetime import date
        from unittest.mock import patch
        from patients.templatetags import sspr_ui
        with patch.object(sspr_ui.timezone, "localdate", return_value=date(2026, 12, 11)):
            self.assertEqual(sspr_ui.age_years(date(1960, 7, 17)), 66)
            self.assertEqual(sspr_ui.age_years(date(1960, 12, 12)), 65)
            self.assertEqual(sspr_ui.age_years(None), "")

    def test_member_id_shows_only_the_last_four(self):
        from patients.templatetags.sspr_ui import masked_id
        self.assertEqual(masked_id("XJ55512344821"), "•••• 4821")
        self.assertEqual(masked_id("4821"), "••••")
        self.assertEqual(masked_id(None), "••••")


class LocalDateTimeTests(SimpleTestCase):
    def test_renders_utc_fallback_and_epoch(self):
        from datetime import datetime, timezone as tz
        from patients.templatetags.sspr_ui import local_datetime
        html = local_datetime(datetime(2026, 12, 10, 21, 40, tzinfo=tz.utc))
        self.assertIn('data-local-format="relative"', html)
        self.assertIn("Dec 10, 2026 21:40 UTC", html)
        self.assertEqual(local_datetime(None), "")
