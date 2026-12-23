from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0008_vkidentity_notifications"),
        ("notifications", "0009_vk_subscriptions_control_delivery"),
    ]
    operations = [
        migrations.RemoveField(model_name="vkidentity", name="notifications_enabled"),
        migrations.RemoveField(model_name="vkidentity", name="notification_version"),
        migrations.RunPython(migrations.RunPython.noop),
    ]
