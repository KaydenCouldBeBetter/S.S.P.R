"""Settings shared by every environment. No secrets here: they come from environment variables.

Sprint 1 holds only what the database build and sign-in tables need. Idle timeout, lockout limits,
the MFA secret encryption adapter and security headers arrive in Sprint 2.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = False
ALLOWED_HOSTS = []

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "patients",
    "allauth",
    "allauth.account",
    "allauth.mfa",
    "axes",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
STATIC_URL = "static/"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]

AUTH_USER_MODEL = "accounts.StaffUser"
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

# Staff sign in with a username. No email address is collected (design decision D5).
ACCOUNT_ADAPTER = "accounts.adapter.AccountAdapter"
ACCOUNT_USER_MODEL_EMAIL_FIELD = None
ACCOUNT_LOGIN_METHODS = {"username"}
ACCOUNT_SIGNUP_FIELDS = ["username*", "password1*", "password2*"]
ACCOUNT_EMAIL_VERIFICATION = "none"
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]

USE_TZ = True
TIME_ZONE = "UTC"


def database(user, password_variable):
    """One connection alias per database user, so SQL Server enforces each role (D2)."""
    return {
        "ENGINE": "mssql",
        "NAME": os.environ.get("DB_NAME", "db_lab2"),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "1433"),
        "USER": user,
        "PASSWORD": os.environ[password_variable],
        "OPTIONS": {"driver": "ODBC Driver 18 for SQL Server", "extra_params": "Encrypt=yes"},
    }


DATABASES = {
    # Django's own sign-in machinery: sessions, accounts, MFA, lockout.
    "default": database("web_app", "DB_WEB_APP_PASSWORD"),
    # Migrations and setup only; never used to serve a request.
    "deploy": database("deploy", "DB_DEPLOY_PASSWORD"),
    # Clinical pages, chosen from the signed-in user's role.
    "rt_provider": database("rt_provider", "DB_RT_PROVIDER_PASSWORD"),
    "rt_nurse": database("rt_nurse", "DB_RT_NURSE_PASSWORD"),
    "rt_ma": database("rt_ma", "DB_RT_MA_PASSWORD"),
    "rt_frontdesk": database("rt_frontdesk", "DB_RT_FRONTDESK_PASSWORD"),
    "rt_billing": database("rt_billing", "DB_RT_BILLING_PASSWORD"),
    "rt_manager": database("rt_manager", "DB_RT_MANAGER_PASSWORD"),
    "rt_sysadmin": database("rt_sysadmin", "DB_RT_SYSADMIN_PASSWORD"),
}
