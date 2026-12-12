"""Serving on Azure App Service (Linux) with Azure SQL Database. Plan: docs/azure-deployment-plan.md.

Every value comes from App Service application settings, never from a file. The database connections
verify the server's certificate (no TrustServerCertificate), unlike the local container settings.
"""
import os

from .base import *  # noqa: F401,F403
from .base import BASE_DIR, DATABASES as SERVING_DATABASES, MIDDLEWARE

# The one public hostname, for example db-lab-2-demo.azurewebsites.net.
HOST = os.environ["DJANGO_ALLOWED_HOST"]
ALLOWED_HOSTS = [HOST]
CSRF_TRUSTED_ORIGINS = [f"https://{HOST}"]

# App Service ends TLS at its front end and forwards plain HTTP to the app with X-Forwarded-Proto.
# Trusting that header is safe only because the worker is reachable through the front end alone.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Static files are collected before deployment and served by WhiteNoise from the app itself.
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MIDDLEWARE = [
    MIDDLEWARE[0],   # SecurityMiddleware stays first
    "whitenoise.middleware.WhiteNoiseMiddleware",
    *MIDDLEWARE[1:],
]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# The free serverless database pauses when idle; the first sign-in after a pause waits for it to resume.
# Connections are reused for up to 10 minutes so a page doesn't pay a TLS handshake and login to Azure SQL
# (about a second across regions) per request. The health check replaces a connection the database dropped
# while pausing. A held connection can delay auto-pause, so watch the monthly free vCore quota.
DATABASES = {
    alias: {
        **config,
        "CONN_MAX_AGE": 600,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {
            **config["OPTIONS"],
            "extra_params": "Encrypt=yes;TrustServerCertificate=no",
            "connection_timeout": 60,
            "connection_retries": 3,
            "connection_retry_backoff_time": 10,
        },
    }
    for alias, config in SERVING_DATABASES.items()
}

# App Service collects stdout and stderr. Patient data never reaches a log message (see accounts/audit.py).
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}

# Temporary measurement: statement counts and database milliseconds per request, no SQL or patient data.
if os.environ.get("DJANGO_REQUEST_TIMING"):
    MIDDLEWARE = ["accounts.request_timing.RequestTimingMiddleware", *MIDDLEWARE]
    LOGGING["loggers"] = {"request_timing": {"handlers": ["console"], "level": "INFO", "propagate": False}}
