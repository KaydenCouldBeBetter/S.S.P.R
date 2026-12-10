"""Staff password change, including the first sign-in change of a temporary password."""
from allauth.account.adapter import get_adapter
from allauth.account.forms import ChangePasswordForm, LoginForm
from django import forms
from django.contrib.auth.hashers import check_password
from django.contrib.auth.validators import UnicodeUsernameValidator

from .models import Role


class StaffLoginForm(LoginForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # allauth links to emailed password reset here. That route is closed.
        self.fields["password"].help_text = ""


class StaffChangePasswordForm(ChangePasswordForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Forgotten-password reset belongs to US-05 and isn't offered from this page.
        self.fields["oldpassword"].help_text = ""

    def clean_oldpassword(self):
        password = self.cleaned_data["oldpassword"]
        # Validating a password must not upgrade its hash before the audited transaction.
        if not check_password(password, self.user.password):
            raise get_adapter().validation_error("enter_current_password")
        return password

    def clean_password1(self):
        password = self.cleaned_data["password1"]
        if check_password(password, self.user.password):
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
