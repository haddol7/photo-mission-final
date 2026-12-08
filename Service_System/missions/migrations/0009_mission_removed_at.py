from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("missions", "0008_mission_schedule")]

    operations = [
        migrations.AddField("mission", "removed_at", models.DateTimeField(blank=True, null=True)),
    ]
