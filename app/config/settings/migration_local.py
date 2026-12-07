"""Database setup against the local container's self-signed certificate."""
from .migration import *  # noqa: F401,F403
from .common import database

DATABASES = {
    "default": {"ENGINE": "django.db.backends.dummy"},
    "deploy": database("deploy", "DB_DEPLOY_PASSWORD", trust_server_certificate=True),
}
