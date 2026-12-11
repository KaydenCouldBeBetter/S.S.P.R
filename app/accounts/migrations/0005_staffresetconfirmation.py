from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0004_temporary_password_issued_at")]

    operations = [
        migrations.CreateModel(
            name="StaffResetConfirmation",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("admin_id", models.IntegerField(db_column="AdminStaffUserId")),
                ("target_id", models.IntegerField(db_column="TargetStaffUserId")),
                ("nonce", models.CharField(db_column="Nonce", max_length=24)),
                ("fingerprint", models.CharField(db_column="Fingerprint", max_length=64)),
                ("issued_at", models.DateTimeField(db_column="IssuedAt")),
            ],
            options={"db_table": "StaffResetConfirmation"},
        ),
        migrations.AddConstraint(
            model_name="staffresetconfirmation",
            constraint=models.UniqueConstraint(fields=("admin_id", "target_id"), name="UQ_StaffResetConfirmation_Pair"),
        ),
    ]
