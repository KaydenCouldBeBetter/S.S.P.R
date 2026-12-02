from django.contrib.auth.models import AbstractUser
from django.db import models


class StaffUser(AbstractUser):
    """Spike version of the custom user model; Sprint 2 builds the full one."""

    role_code = models.CharField(max_length=20, db_column="RoleCode")

    class Meta:
        db_table = "StaffUser"
