from django.conf import settings
from django.db import migrations


def enable_team_staff(apps, schema_editor):
    alias = schema_editor.connection.alias
    app_label, model_name = settings.AUTH_USER_MODEL.split(".")
    User = apps.get_model(app_label, model_name)
    Team = apps.get_model("festivals", "OrganizerTeam")
    group_ids = Team.objects.using(alias).values_list("group_id", flat=True)
    User.objects.using(alias).filter(groups__in=group_ids).update(is_staff=True)


class Migration(migrations.Migration):
    dependencies = [
        ("festivals", "0008_organizer_teams"),
        ("accounts", "0006_hidden_teams"),
    ]

    operations = [migrations.RunPython(enable_team_staff, migrations.RunPython.noop)]
