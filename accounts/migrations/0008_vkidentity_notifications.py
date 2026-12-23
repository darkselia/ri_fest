from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0007_vkattempt_vkidentity")]

    operations = [
        migrations.AddField(
            model_name="vkidentity",
            name="notifications_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="vkidentity",
            name="notification_version",
            field=models.PositiveBigIntegerField(default=0),
        ),
    ]
