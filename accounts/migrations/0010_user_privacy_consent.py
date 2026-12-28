from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0009_remove_vk_notification_switch")]

    operations = [
        migrations.AddField(
            model_name="user",
            name="privacy_consent_at",
            field=models.DateTimeField(
                "Согласие на обработку персональных данных получено",
                null=True,
                editable=False,
            ),
        ),
        migrations.AddField(
            model_name="user",
            name="privacy_consent_version",
            field=models.CharField(
                "Версия согласия на обработку персональных данных",
                max_length=20,
                blank=True,
                editable=False,
            ),
        ),
    ]
