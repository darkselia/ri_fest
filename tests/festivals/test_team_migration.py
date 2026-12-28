import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


@pytest.mark.django_db(transaction=True)
def test_migration_preserves_group_membership_and_existing_festival():
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    previous = [
        target
        for target in latest
        if target[0]
        not in ("applications", "festivals", "accounts", "notifications", "content")
    ] + [
        ("content", "0013_site_branding"),
        # ApplicationCreation depends on the team migration being tested.
        ("applications", "0018_info_rich_text"),
        ("festivals", "0007_remove_festival_theme"),
        ("accounts", "0005_user_hide_archived_festivals"),
    ]
    try:
        executor.migrate(previous)
        apps = executor.loader.project_state(previous).apps
        Group = apps.get_model("auth", "Group")
        User = apps.get_model("accounts", "User")
        Festival = apps.get_model("festivals", "Festival")
        renamed = Group.objects.filter(name="Организаторы РИ-фест").first()
        group = Group.objects.filter(name="Организаторы").first()
        if group is None and renamed is not None:
            group = renamed
            group.name = "Организаторы"
            group.save(update_fields=["name"])
        elif group is None:
            group = Group.objects.create(name="Организаторы")
        elif renamed is not None:
            renamed.delete()
        Permission = apps.get_model("auth", "Permission")
        permission = Permission.objects.get(
            content_type__app_label="auth", codename="view_group"
        )
        group.permissions.add(permission)
        user = User.objects.create(email="migration-team@example.invalid")
        user.groups.add(group)
        festival = Festival.objects.create(name="Сохранённый фестиваль")
        group_id, user_id, festival_id = group.pk, user.pk, festival.pk

        executor = MigrationExecutor(connection)
        executor.migrate(latest)
        apps = executor.loader.project_state(latest).apps
        Group = apps.get_model("auth", "Group")
        User = apps.get_model("accounts", "User")
        Festival = apps.get_model("festivals", "Festival")
        renamed = Group.objects.get(pk=group_id)
        assert renamed.name == "Организаторы РИ-фест"
        assert renamed.permissions.filter(pk=permission.pk).exists()
        assert renamed.permissions.filter(
            content_type__app_label="applications", codename="view_application"
        ).exists()
        assert User.objects.get(pk=user_id).groups.filter(pk=group_id).exists()
        festival = Festival.objects.get(pk=festival_id)
        assert festival.name == "Сохранённый фестиваль"
        assert festival.team.is_test
    finally:
        MigrationExecutor(connection).migrate(latest)
