"""Throwaway settings for the environment spike. All secrets come from the environment."""
import os

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
USE_TZ = True
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "accounts",
    "allauth",
    "allauth.account",
    "allauth.mfa",
    "axes",
]
AUTH_USER_MODEL = "accounts.StaffUser"
MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "axes.middleware.AxesMiddleware",
]
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]

_options = {
    "driver": "ODBC Driver 18 for SQL Server",
    # TrustServerCertificate is for the local self-signed certificate only.
    "extra_params": "Encrypt=yes;TrustServerCertificate=yes",
}
if os.environ.get("SPIKE_PYTHON_DRIVER"):
    _options["python_driver"] = os.environ["SPIKE_PYTHON_DRIVER"]


def _db(user, password_var):
    return {
        "ENGINE": "mssql",
        "NAME": "db_spike",
        "HOST": "127.0.0.1",
        "PORT": "1433",
        "USER": user,
        "PASSWORD": os.environ[password_var],
        "OPTIONS": dict(_options),
    }


DATABASES = {
    "default": _db("web_app", "DB_WEB_APP_PASSWORD"),
    "deploy": _db("deploy", "DB_DEPLOY_PASSWORD"),
    "rt_nurse": _db("rt_nurse", "DB_RT_NURSE_PASSWORD"),
    "rt_frontdesk": _db("rt_frontdesk", "DB_RT_FRONTDESK_PASSWORD"),
}
