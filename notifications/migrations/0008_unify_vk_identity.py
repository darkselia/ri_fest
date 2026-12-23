from django.db import migrations, models


def copy_bindings(apps, schema_editor):
    alias = schema_editor.connection.alias
    identities = apps.get_model("accounts", "VKIdentity").objects.using(alias)
    bindings = apps.get_model("notifications", "VKNotificationBinding").objects.using(
        alias
    )
    deliveries = apps.get_model("notifications", "NotificationDelivery").objects.using(
        alias
    )
    for binding in bindings.filter(active=True).iterator():
        identity = identities.filter(user_id=binding.user_id).first()
        if identity is None:
            if identities.filter(vk_user_id=binding.vk_user_id).exists():
                continue
            identity = identities.create(
                user_id=binding.user_id, vk_user_id=binding.vk_user_id
            )
        if identity.vk_user_id != binding.vk_user_id:
            continue
        identities.filter(pk=identity.pk).update(
            notifications_enabled=True, notification_version=binding.version
        )
        deliveries.filter(
            recipient_id=binding.user_id,
            channel="vk",
            status="pending",
            vk_binding_version=binding.version,
        ).update(vk_identity_id=identity.pk)


def restore_bindings(apps, schema_editor):
    alias = schema_editor.connection.alias
    identities = apps.get_model("accounts", "VKIdentity").objects.using(alias)
    bindings = apps.get_model("notifications", "VKNotificationBinding").objects.using(
        alias
    )
    deliveries = apps.get_model("notifications", "NotificationDelivery").objects.using(
        alias
    )
    for identity in identities.filter(notification_version__gt=0).iterator():
        bindings.create(
            user_id=identity.user_id,
            vk_user_id=identity.vk_user_id,
            active=identity.notifications_enabled,
            version=identity.notification_version,
        )
    deliveries.filter(channel="vk", status="pending").exclude(
        vk_identity_id__in=identities.values("pk")
    ).update(status="skipped")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0008_vkidentity_notifications"),
        ("notifications", "0007_notificationdelivery_vk_binding_version_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="notificationdelivery",
            name="vk_identity_id",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        migrations.RunPython(copy_bindings, restore_bindings),
        migrations.DeleteModel(name="VKNotificationBinding"),
    ]
