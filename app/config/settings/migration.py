"""Database migrations and synthetic seeding as the deploy user."""
from .common import *  # noqa: F401,F403
from .common import database

DATABASES = {
    "default": {"ENGINE": "django.db.backends.dummy"},
    "deploy": database("deploy", "DB_DEPLOY_PASSWORD"),
}
