from django.db import migrations


def grant_site_settings_permissions(apps, schema_editor):
    alias = schema_editor.connection.alias
    content_type, _ = (
        apps.get_model("contenttypes", "ContentType")
        .objects.using(alias)
        .get_or_create(app_label="content", model="sitesettings")
    )
    group, _ = (
        apps.get_model("auth", "Group")
        .objects.using(alias)
        .get_or_create(name="Организаторы")
    )
    for action in ("view", "change"):
        permission, _ = (
            apps.get_model("auth", "Permission")
            .objects.using(alias)
            .get_or_create(
                content_type=content_type,
                codename=f"{action}_sitesettings",
                defaults={"name": f"Can {action} site settings"},
            )
        )
        group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [("content", "0007_site_settings")]

    operations = [
        migrations.RunPython(grant_site_settings_permissions, migrations.RunPython.noop)
    ]
