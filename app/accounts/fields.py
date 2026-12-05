"""Column types that match the data dictionary where Django's defaults differ."""
from django.db import models


class VarCharField(models.CharField):
    """varchar instead of nvarchar, for ASCII codes."""

    def db_type(self, connection):
        return f"varchar({self.max_length})"


class DateTimeSecondsField(models.DateTimeField):
    """datetime2(0): whole seconds, stored in UTC."""

    def db_type(self, connection):
        return "datetime2(0)"
