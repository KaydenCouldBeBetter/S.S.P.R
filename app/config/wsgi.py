import os

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")
if "deploy" in settings.DATABASES:
    raise ImproperlyConfigured("Database deployment settings cannot serve web requests.")
application = get_wsgi_application()
