from django import forms
from django.core.validators import RegexValidator


class PatientSearchForm(forms.Form):
    last_name_prefix = forms.CharField(
        label="Start of last name", required=False, max_length=60, empty_value=None
    )
    date_of_birth = forms.DateField(
        label="Date of birth",
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    phone = forms.CharField(
        label="Phone number",
        required=False,
        empty_value=None,
        max_length=10,
        help_text="Enter 10 digits.",
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "numeric"}),
        validators=[RegexValidator(r"\A[0-9]{10}\Z", "Enter a 10-digit phone number.")],
    )

    def clean_last_name_prefix(self):
        prefix = self.cleaned_data["last_name_prefix"]
        # SQL Server's nvarchar limit counts UTF-16 code units.
        if prefix and len(prefix.encode("utf-16-le")) > 120:
            raise forms.ValidationError("The last name prefix is too long.")
        return prefix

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
