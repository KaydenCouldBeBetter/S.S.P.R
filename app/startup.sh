#!/bin/sh
# App Service startup command (docs/azure-deployment-plan.md). Runs in the deployed app folder.
set -e
# The first deploy log shows whether the image has the SQL Server driver the app needs.
python -c "import pyodbc; print('ODBC drivers:', pyodbc.drivers())"
exec gunicorn --bind=0.0.0.0:${PORT:-8000} --workers 2 --timeout 120 --access-logfile - \
  --access-logformat '%(t)s "%(m)s %(U)s" %(s)s %(L)ss' config.wsgi
