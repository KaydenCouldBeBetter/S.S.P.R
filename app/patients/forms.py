import re

from django import forms

# ASCII digits with the usual separators, optionally led by +1. re.ASCII keeps \d and \s to ASCII.
_PHONE_SHAPE = re.compile(r"(\+1[\s.-]?)?[0-9\s().-]+", re.ASCII)


class PatientSearchForm(forms.Form):
    last_name_prefix = forms.CharField(
        label="Last name starts with", required=False, max_length=60, empty_value=None,
        help_text="At least 2 letters",
    )
    date_of_birth = forms.DateField(
        label="Date of birth",
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    phone = forms.CharField(
        label="Phone",
        required=False,
        empty_value=None,
        max_length=20,
        help_text="Any format, 10 digits",
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "off"}),
    )

    def clean_last_name_prefix(self):
        prefix = self.cleaned_data["last_name_prefix"]
        # SQL Server's nvarchar limit counts UTF-16 code units.
        if prefix and len(prefix.encode("utf-16-le")) > 120:
            raise forms.ValidationError("The last name prefix is too long.")
        return prefix

    def clean_phone(self):
        """Accept the usual ways a phone number is written and pass only the 10 digits on.

        Only ASCII digits, spaces, brackets, dots, dashes and a leading "+1" are accepted, so look-alike
        digits from other scripts are refused rather than silently converted.
        """
        phone = self.cleaned_data["phone"]
        if phone is None:
            return None
        if not _PHONE_SHAPE.fullmatch(phone):
            raise forms.ValidationError("Enter a 10-digit phone number.")
        digits = re.sub(r"[^0-9]", "", phone)
        if len(digits) == 11 and digits.startswith("1"):
            digits = digits[1:]
        if len(digits) != 10:
            raise forms.ValidationError("Enter a 10-digit phone number.")
        return digits

    def clean(self):
        cleaned = super().clean()
        if not self.errors and not (
            len(cleaned["last_name_prefix"] or "") >= 2
            or cleaned["date_of_birth"]
            or cleaned["phone"]
        ):
            raise forms.ValidationError(
                "Enter at least two characters of the last name, a date of birth, or a phone number."
            )
        return cleaned
