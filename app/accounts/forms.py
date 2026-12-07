"""Staff password change, including the first sign-in change of a temporary password."""
from allauth.account.forms import ChangePasswordForm
from django import forms
from django.contrib.auth.validators import UnicodeUsernameValidator

from .models import Role


class StaffChangePasswordForm(ChangePasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Forgotten-password reset belongs to US-05 and isn't offered from this page.
        self.fields["oldpassword"].help_text = ""

    def clean_password1(self):
        password = self.cleaned_data["password1"]
        if self.user.check_password(password):
            raise forms.ValidationError(
                "Choose a password different from your current one.", code="password_unchanged"
            )
        return password


class StaffAccountCreateForm(forms.Form):
    """The System Admin supplies identity and role; the service creates the credential."""

    first_name = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"autocomplete": "off"}))
    last_name = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"autocomplete": "off"}))
    credentials = forms.CharField(max_length=10, required=False, help_text="For example, MD, NP, RN or CMA.")
    username = forms.CharField(
        max_length=150, validators=[UnicodeUsernameValidator()],
        widget=forms.TextInput(attrs={"autocomplete": "off", "autocapitalize": "none", "spellcheck": "false"}),
    )
    role_code = forms.ChoiceField(
        label="Role", choices=Role.choices, widget=forms.RadioSelect,
        error_messages={"invalid_choice": "Choose one valid staff role."},
    )
