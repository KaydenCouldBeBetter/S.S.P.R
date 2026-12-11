"""Settings shared by the serving and database setup entry points."""
import os
from datetime import timedelta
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
    "reports",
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
    # Apply the staff cache policy after audit and Axes can replace a response.
    "accounts.middleware.StaffMfaMiddleware",
    "accounts.audit.AuthAuditMiddleware",
    "axes.middleware.AxesMiddleware",
    # Turns a signed-in user's plain-text 403 into the shell's Access denied page (spec 08 §9.7).
    "accounts.error_pages.AccessDeniedPageMiddleware",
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
        "patients.context_processors.shell",
    ]},
}]
# Every form field renders through staff/forms/field.html (label, hint, input, error; spec 08 §4.5).
FORM_RENDERER = "config.form_renderer.StaffFormRenderer"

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
ACCOUNT_FORMS = {"login": "accounts.forms.StaffLoginForm"}
ACCOUNT_USER_MODEL_EMAIL_FIELD = None
ACCOUNT_LOGIN_METHODS = {"username"}
ACCOUNT_SIGNUP_FIELDS = ["username*", "password1*", "password2*"]
ACCOUNT_EMAIL_VERIFICATION = "none"
# Axes handles per-account password failures. Keep a separate per-address guard
# for passwords so allauth's shared login_failed policy still covers MFA.
ACCOUNT_RATE_LIMITS = {"password_login_failed": "10/m/ip"}
LOGIN_URL = "account_login"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "account_login"

MFA_ADAPTER = "accounts.adapter.StaffMFAAdapter"
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]
MFA_TRUST_ENABLED = False
MFA_REAUTHENTICATION_REQUIRED = True

SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_SERIALIZER = "accounts.encryption.EncryptedSessionSerializer"
# Hard 12-hour absolute session limit; idle lock (15 min) is enforced in middleware.
STAFF_IDLE_LOCK_SECONDS = int(os.environ.get("DJANGO_SESSION_IDLE_SECONDS", "900"))
STAFF_SESSION_MAX_SECONDS = int(os.environ.get("DJANGO_SESSION_MAX_SECONDS", "43200"))
SESSION_COOKIE_AGE = STAFF_SESSION_MAX_SECONDS
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
ACCOUNT_SESSION_REMEMBER = False

# Count a staff account's failures across peer addresses (US-04).
AXES_HANDLER = "accounts.lockout.StaffLockoutHandler"
AXES_LOCKOUT_PARAMETERS = ["username"]
AXES_FAILURE_LIMIT = int(os.environ.get("DJANGO_LOCKOUT_FAILURE_LIMIT", "5"))
AXES_COOLOFF_TIME = timedelta(minutes=int(os.environ.get("DJANGO_LOCKOUT_MINUTES", "15")))
AXES_RESET_ON_SUCCESS = True
AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT = False
AXES_ENABLE_RETRY_AFTER_HEADER = True
AXES_USERNAME_CALLABLE = "accounts.audit.attempted_username"
AXES_CLIENT_IP_CALLABLE = "accounts.audit.client_ip"
AXES_SENSITIVE_PARAMETERS = ["username", "ip_address", "login", "code", "next"]

USE_TZ = True
TIME_ZONE = "UTC"


def database(user, password_variable, *, trust_server_certificate=False):
    """One connection alias per database user, so SQL Server enforces each role (D2)."""
    extra_params = "Encrypt=yes"
    if trust_server_certificate:
        extra_params += ";TrustServerCertificate=yes"
    return {
        "ENGINE": "mssql",
        "NAME": os.environ.get("DB_NAME", "db_lab2"),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "1433"),
        "USER": user,
        "PASSWORD": os.environ[password_variable],
        "OPTIONS": {"driver": "ODBC Driver 18 for SQL Server", "extra_params": extra_params},
    }
