"""Local development against the SQL Server container."""
from .base import *  # noqa: F401,F403
from .base import DATABASES as SERVING_DATABASES

ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
# Local serving is plain HTTP on loopback only.
SECURE_SSL_REDIRECT = False
SECURE_HSTS_SECONDS = 0

# The local container presents a self-signed certificate. The connection is still encrypted.
DATABASES = {
    alias: {
        **config,
        "OPTIONS": {**config["OPTIONS"], "extra_params": "Encrypt=yes;TrustServerCertificate=yes"},
    }
    for alias, config in SERVING_DATABASES.items()
}
