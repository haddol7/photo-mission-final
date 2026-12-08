from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("missions", "0007_treasure_pose")]

    operations = [
        migrations.AddField(
            model_name="mission",
            name="schedule_kind",
            field=models.CharField(
                choices=[("any", "날짜 제한 없음"), ("once", "특정 날짜"), ("daily", "매일"),
                         ("weekly", "매주"), ("monthly", "매달")],
                default="any", db_default="any", max_length=7,
            ),
        ),
        migrations.AddField(
            model_name="mission",
            name="schedule_start",
            field=models.DateField(blank=True, null=True),
        ),
    ]
