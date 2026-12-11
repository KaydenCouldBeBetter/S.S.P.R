import accounts.fields
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_stafflockoutwindow")]

    operations = [
        migrations.AddField(
            model_name="staffuser",
            name="temporary_password_issued_at",
            field=accounts.fields.DateTimeSecondsField(
                blank=True, db_column="TemporaryPasswordIssuedAt", null=True,
            ),
        ),
    ]
