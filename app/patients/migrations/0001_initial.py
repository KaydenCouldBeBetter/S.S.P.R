import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="BreakGlassHold",
            fields=[
                ("break_glass_id", models.BigIntegerField(db_column="BreakGlassId", primary_key=True, serialize=False)),
                ("staff_user_id", models.IntegerField(db_column="StaffUserId")),
                ("started_at", models.DateTimeField(db_column="StartedAt", default=django.utils.timezone.now)),
                ("ended_at", models.DateTimeField(blank=True, db_column="EndedAt", null=True)),
            ],
            options={"db_table": "BreakGlassHold"},
        ),
    ]
