from django.db import migrations
from django.db.models import Exists, OuterRef


def skip_previously_disabled_deliveries(apps, schema_editor):
    alias = schema_editor.connection.alias
    identities = apps.get_model("accounts", "VKIdentity").objects.using(alias)
    deliveries = apps.get_model("notifications", "NotificationDelivery").objects.using(
        alias
    )
    current = identities.filter(
        pk=OuterRef("vk_identity_id"),
        notifications_enabled=True,
        notification_version=OuterRef("vk_binding_version"),
    )
    deliveries.filter(channel="vk", status="pending").filter(~Exists(current)).update(
        status="skipped"
    )


class Migration(migrations.Migration):
    dependencies = [("notifications", "0008_unify_vk_identity")]
    operations = [
        migrations.RunPython(skip_previously_disabled_deliveries),
        migrations.RemoveField(
            model_name="notificationdelivery", name="vk_binding_version"
        ),
    ]
