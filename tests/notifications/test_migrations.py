import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


@pytest.mark.django_db(transaction=True)
def test_legacy_preferences_are_migrated_before_models_are_removed():
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    previous = [target for target in latest if target[0] != "notifications"]
    previous.append(("notifications", "0001_initial"))
    try:
        executor.migrate(previous)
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
