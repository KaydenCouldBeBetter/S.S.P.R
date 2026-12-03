"""Local development against the SQL Server container. Never used for the deployed app."""
from .base import *  # noqa: F401,F403
from .base import DATABASES

DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

# The local container presents a self-signed certificate. The connection is still encrypted.
for _config in DATABASES.values():
    _config["OPTIONS"]["extra_params"] = "Encrypt=yes;TrustServerCertificate=yes"
