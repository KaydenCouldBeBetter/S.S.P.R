"""Staff password change, including the first sign-in change of a temporary password."""
from allauth.account.forms import ChangePasswordForm
from django import forms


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
