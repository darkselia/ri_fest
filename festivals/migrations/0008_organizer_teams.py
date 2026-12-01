import django.db.models.deletion
from django.db import migrations, models


def migrate_teams(apps, schema_editor):
    alias = schema_editor.connection.alias
    Group = apps.get_model("auth", "Group")
    Team = apps.get_model("festivals", "OrganizerTeam")
    groups = Group.objects.using(alias)
    old = groups.filter(name="Организаторы").first()
    existing = groups.filter(name="Организаторы РИ-фест").first()
    if old and existing and old.pk != existing.pk:
        raise RuntimeError(
            "Группы организаторов конфликтуют; объедините их до миграции."
        )
    if old:
        old.name = "Организаторы РИ-фест"
        old.save(using=alias, update_fields=["name"])
        existing = old
    if existing is None:
        existing = groups.create(name="Организаторы РИ-фест")
    Team.objects.using(alias).get_or_create(
        group_id=existing.pk, defaults={"is_site": True}
    )
    test_group, _ = groups.get_or_create(name="Тестовая")
    test_team, _ = Team.objects.using(alias).get_or_create(
        group_id=test_group.pk, defaults={"is_test": True}
    )
    if not test_team.is_test:
        raise RuntimeError("Группа «Тестовая» уже занята другой командой.")
    test_group.permissions.add(
        *existing.permissions.using(alias).filter(
            content_type__app_label__in=("festivals", "applications")
        )
    )
    apps.get_model("festivals", "Festival").objects.using(alias).update(
        team_id=test_team.pk
    )


class Migration(migrations.Migration):
    dependencies = [
        ("festivals", "0007_remove_festival_theme"),
        ("applications", "0018_info_rich_text"),
        ("content", "0008_site_settings_permissions"),
    ]

    operations = [
        migrations.CreateModel(
            name="OrganizerTeam",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("is_test", models.BooleanField(default=False)),
                ("is_site", models.BooleanField(default=False)),
                (
                    "group",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="organizer_team",
                        to="auth.group",
                    ),
                ),
            ],
            options={
                "verbose_name": "команда организаторов",
                "verbose_name_plural": "команды организаторов",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("is_test",),
                        condition=models.Q(is_test=True),
                        name="one_test_team",
                    ),
                    models.UniqueConstraint(
                        fields=("is_site",),
                        condition=models.Q(is_site=True),
                        name="one_site_team",
                    ),
                ],
            },
        ),
        migrations.AddField(
            model_name="festival",
            name="team",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="festivals",
                to="festivals.organizerteam",
                verbose_name="Команда организаторов",
            ),
        ),
        migrations.AddField(
            model_name="festival",
            name="is_demo_seed",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.RunPython(migrate_teams, migrations.RunPython.noop),
    ]
