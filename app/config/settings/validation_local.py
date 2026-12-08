"""Settings for the disposable SQL suites that compare runtime results with fixture and audit rows."""
import os

from django.core.exceptions import ImproperlyConfigured

from .local import *  # noqa: F401,F403
from .local import DATABASES as SERVING_DATABASES

if os.environ.get("DB_NAME") not in {"db_lab2_test", "db_lab2_gap"}:
    raise ImproperlyConfigured("SQL validation settings require a disposable lab database")

from .migration_local import DATABASES as MIGRATION_DATABASES  # noqa: E402

DATABASES = {**SERVING_DATABASES, "deploy": MIGRATION_DATABASES["deploy"]}
