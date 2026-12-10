"""Request-serving settings with least-privilege database users."""
from .common import *  # noqa: F401,F403
from .common import database

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
# NFR-09. A short HSTS lifetime until the deployed hostname has proved stable over HTTPS.
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 3600

DATABASES = {
    # Django's own sign-in machinery: sessions, accounts, MFA, lockout.
    "default": database("web_app", "DB_WEB_APP_PASSWORD"),
    # Clinical pages, chosen from the signed-in user's role.
    "rt_provider": database("rt_provider", "DB_RT_PROVIDER_PASSWORD"),
    "rt_nurse": database("rt_nurse", "DB_RT_NURSE_PASSWORD"),
    "rt_ma": database("rt_ma", "DB_RT_MA_PASSWORD"),
    "rt_frontdesk": database("rt_frontdesk", "DB_RT_FRONTDESK_PASSWORD"),
    "rt_billing": database("rt_billing", "DB_RT_BILLING_PASSWORD"),
    "rt_manager": database("rt_manager", "DB_RT_MANAGER_PASSWORD"),
    "rt_sysadmin": database("rt_sysadmin", "DB_RT_SYSADMIN_PASSWORD"),
}
