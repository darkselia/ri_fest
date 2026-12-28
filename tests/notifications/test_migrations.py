from copy import copy

import pytest
from django.db import connection, migrations
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor


def migrate_empty_test_database_to_legacy(executor, previous):
    executor.migrate([("accounts", "0009_remove_vk_notification_switch")])
    executor = MigrationExecutor(connection)
    rollback_plan = executor.migration_plan(previous)
    with pytest.raises(IrreversibleError):
        executor.migrate([("accounts", "0008_vkidentity_notifications")])
    # The test database has no VK bindings yet. Enable the old schema only to
    # seed historical fixtures and exercise the production forward migration.
    for migration, backwards in rollback_plan:
        if backwards and migration.name in (
            "0009_remove_vk_notification_switch",
            "0009_vk_subscriptions_control_delivery",
        ):
            migration.operations = [
                copy(operation) if not operation.reversible else operation
                for operation in migration.operations
            ]
            for operation in migration.operations:
                if not operation.reversible:
                    operation.reverse_code = migrations.RunPython.noop
    executor.migrate(previous)


@pytest.mark.django_db(transaction=True)
def test_vk_migration_keeps_login_identity_when_legacy_profiles_conflict():
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    previous = [
        target for target in latest if target[0] not in ("accounts", "notifications")
    ]
    previous.append(("accounts", "0008_vkidentity_notifications"))
    previous.append(
        ("notifications", "0007_notificationdelivery_vk_binding_version_and_more")
    )
    try:
        migrate_empty_test_database_to_legacy(executor, previous)
        apps = executor.loader.project_state(previous).apps
        User = apps.get_model("accounts", "User")
        Identity = apps.get_model("accounts", "VKIdentity")
        Binding = apps.get_model("notifications", "VKNotificationBinding")
        only_notifications = User.objects.create(email="vk-only@example.invalid")
        conflict = User.objects.create(email="vk-conflict@example.invalid")
        Binding.objects.create(user=only_notifications, vk_user_id=456, version=3)
        Identity.objects.create(user=conflict, vk_user_id=789)
        Binding.objects.create(user=conflict, vk_user_id=999)

        MigrationExecutor(connection).migrate(latest)
        Identity = (
            MigrationExecutor(connection)
            .loader.project_state(latest)
            .apps.get_model("accounts", "VKIdentity")
        )
        imported = Identity.objects.get(user_id=only_notifications.pk)
        assert imported.vk_user_id == 456
        preserved = Identity.objects.get(user_id=conflict.pk)
        assert preserved.vk_user_id == 789
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
def test_legacy_preferences_are_migrated_before_models_are_removed():
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    previous = [
        target for target in latest if target[0] not in ("accounts", "notifications")
    ]
    previous.append(("accounts", "0008_vkidentity_notifications"))
    previous.append(("notifications", "0001_initial"))
    try:
        migrate_empty_test_database_to_legacy(executor, previous)
        apps = executor.loader.project_state(previous).apps
        User = apps.get_model("accounts", "User")
        Group = apps.get_model("auth", "Group")
        Team = apps.get_model("festivals", "OrganizerTeam")
        Preference = apps.get_model("notifications", "OrganizerNotificationPreference")
        Channel = apps.get_model("notifications", "OrganizerNotificationChannel")
        user = User.objects.create(email="legacy-notifications@example.invalid")
        group = Group.objects.create(name="Тест переноса подписки")
        team = Team.objects.create(group=group)
        user.groups.add(group)
        preference = Preference.objects.create(user=user, channels_configured=True)
        Channel.objects.create(preference=preference, channel="email")
        executor = MigrationExecutor(connection)
        executor.migrate(latest)
        apps = executor.loader.project_state(latest).apps
        Subscription = apps.get_model("notifications", "NotificationSubscription")
        assert (
            Subscription.objects.filter(
                user_id=user.pk, team_id=team.pk, channel="email"
            ).count()
            == 5
        )
        with pytest.raises(LookupError):
            apps.get_model("notifications", "OrganizerNotificationPreference")
    finally:
        MigrationExecutor(connection).migrate(latest)
