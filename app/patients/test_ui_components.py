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
    def test_lists_each_field_error_with_a_link_and_skips_form_errors(self):
        form = _VitalsForm(data={"systolic": "979"})
        form.is_valid()
        html = render("{% error_summary %}", form=form)
        self.assertIn("1 value needs fixing before you can continue:", html)
        self.assertIn('<a href="#id_systolic">Systolic: ', html)
        self.assertNotIn("Whole-form problem", html)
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
