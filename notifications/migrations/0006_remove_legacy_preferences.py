from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0005_notificationdispatch"),
    ]

    operations = [
        migrations.DeleteModel(name="OrganizerNotificationChannel"),
        migrations.DeleteModel(name="OrganizerNotificationPreference"),
    ]
