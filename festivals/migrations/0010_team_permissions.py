from django.db import migrations


def grant_team_permissions(apps, schema_editor):
    alias = schema_editor.connection.alias
    Team = apps.get_model("festivals", "OrganizerTeam")
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    allowed = {
        ("festivals", "festival"): (
            "add",
            "view",
            "change",
            "delete",
            "publish",
            "restore",
        ),
        ("applications", "application"): ("add", "view", "change"),
        ("applications", "formfield"): ("add", "view", "change", "delete"),
        ("applications", "formoption"): ("add", "view", "change", "delete"),
        ("applications", "serviceoption"): ("add", "view", "change", "delete"),
    }
    site = {
        ("content", "page"): ("add", "view", "change", "delete"),
        ("content", "contentfile"): ("add", "view", "change", "delete"),
        ("content", "sitesettings"): ("view", "change"),
    }
    for team in Team.objects.using(alias).select_related("group"):
        models = {**allowed, **(site if team.is_site else {})}
        for (app_label, model), actions in models.items():
            content_type, _ = ContentType.objects.using(alias).get_or_create(
                app_label=app_label, model=model
            )
            for action in actions:
                permission, _ = Permission.objects.using(alias).get_or_create(
                    content_type=content_type,
                    codename=f"{action}_{model}",
                    defaults={"name": f"Can {action} {model}"},
                )
                team.group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [("festivals", "0009_team_staff")]

    operations = [
        migrations.RunPython(grant_team_permissions, migrations.RunPython.noop)
    ]
