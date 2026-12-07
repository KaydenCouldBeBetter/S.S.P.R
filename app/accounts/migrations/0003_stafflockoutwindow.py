from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_encrypt_mfa_secrets")]

    operations = [
        migrations.CreateModel(
            name="StaffLockoutWindow",
            fields=[
                ("username", models.CharField(max_length=150, primary_key=True, serialize=False)),
                ("failures", models.JSONField(default=list)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("locked_until", models.DateTimeField(blank=True, null=True)),
            ],
        ),
    ]
