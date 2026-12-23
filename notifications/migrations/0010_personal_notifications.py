import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("notifications", "0009_vk_subscriptions_control_delivery")]
    operations = [
        migrations.AddField(
            model_name="notificationevent",
            name="dedupe_key",
            field=models.CharField(blank=True, max_length=100, null=True, unique=True),
        ),
        migrations.AlterField(
            model_name="notificationevent",
            name="event_type",
            field=models.CharField(
                choices=[
                    ("first_submission", "Первая отправка анкеты"),
                    ("repeated_submission", "Повторная отправка анкеты"),
                    ("updated", "Изменение анкеты"),
                    ("withdrawn", "Отзыв анкеты"),
                    ("restored", "Восстановление участия"),
                    ("festival_soon", "Фестиваль скоро начнётся"),
                    ("form_changed", "Форма анкеты изменилась"),
                ],
                max_length=32,
            ),
        ),
        migrations.AlterField(
            model_name="notificationsubscription",
            name="team",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                to="festivals.organizerteam",
            ),
        ),
        migrations.AddConstraint(
            model_name="notificationsubscription",
            constraint=models.UniqueConstraint(
                fields=("user", "event_type", "channel"),
                condition=models.Q(team__isnull=True),
                name="unique_personal_notification_subscription",
            ),
        ),
    ]
