import pytest
from django.contrib.auth.models import Group
from django.core import signing
from django.urls import reverse

from festivals.models import OrganizerTeam
from notifications.channels import selected_channels, team_enabled
from notifications.models import OrganizerNotificationPreference

pytestmark = pytest.mark.django_db


@pytest.fixture
def organizer(django_user_model):
    user = django_user_model.objects.create_user(
        "organizer@example.invalid", "password", is_staff=True
    )
    group, _ = Group.objects.get_or_create(name="Организаторы РИ-фест")
    OrganizerTeam.objects.get_or_create(group=group)
    user.groups.add(group)
    return user


def test_single_team_and_permissions(client, organizer, django_user_model):
    url = reverse("notifications:preferences")
    client.force_login(organizer)
    response = client.get(url)
    assert response.status_code == 200
    assert "Каналы доставки" in response.content.decode()
    assert "Команды</h2>" not in response.content.decode()
    assert client.post(url, {"action": "teams"}).status_code == 403
    member = django_user_model.objects.create_user("member@example.invalid", "password")
    client.force_login(member)
    assert client.get(url).status_code == 403
    assert client.post(url, {"action": "clear_channels"}).status_code == 403


def test_superuser_without_teams_can_manage_notifications(client, django_user_model):
    user = django_user_model.objects.create_superuser(
        "admin@example.invalid", "password"
    )
    client.force_login(user)
    url = reverse("notifications:preferences")
    assert url in client.get(reverse("accounts:profile")).content.decode()
    response = client.get(url)
    assert response.status_code == 200
    assert "Каналы доставки" in response.content.decode()
    assert "Команды</h2>" not in response.content.decode()
    assert client.post(url, {"action": "clear_channels"}).status_code == 302
    assert OrganizerNotificationPreference.objects.get(user=user).channels_configured
    assert client.post(url, {"action": "teams"}).status_code == 403


def test_team_selection_and_stale_membership(client, organizer):
    group = Group.objects.create(name="Другая команда")
    team = OrganizerTeam.objects.create(group=group)
    organizer.groups.add(group)
    current = list(
        OrganizerTeam.objects.filter(group__in=organizer.groups.all()).values_list(
            "pk", flat=True
        )
    )
    snapshot = signing.dumps(sorted(current), salt="notifications.teams")
    client.force_login(organizer)
    url = reverse("notifications:preferences")
    assert (
        client.post(
            url, {"action": "teams", "teams": [team.pk], "snapshot": snapshot}
        ).status_code
        == 302
    )
    preference = OrganizerNotificationPreference.objects.get(user=organizer)
    other = next(pk for pk in current if pk != team.pk)
    assert not team_enabled(organizer, other, preference)
    assert team_enabled(organizer, team.pk, preference)
    organizer.groups.remove(group)
    assert team_enabled(organizer, other, preference)
    assert not team_enabled(organizer, team.pk, preference)
    organizer.groups.add(group)
    another_group = Group.objects.create(name="Новая команда")
    OrganizerTeam.objects.create(group=another_group)
    organizer.groups.add(another_group)
    response = client.post(
        url, {"action": "teams", "teams": [team.pk], "snapshot": snapshot}
    )
    assert "Состав команд изменился" in response.content.decode()
    assert list(preference.muted_teams.values_list("pk", flat=True)) == [other]


def test_multiple_channels_and_unavailable_choice(
    client, organizer, settings, monkeypatch
):
    from notifications import channels

    class Channel:
        def __init__(self, label):
            self.label = label

        def available(self, user):
            return True

    monkeypatch.setattr(
        channels,
        "CHANNELS",
        {"email": Channel("Email"), "telegram": Channel("Telegram")},
    )
    settings.NOTIFICATION_ENABLED_CHANNELS = ("email", "telegram")
    client.force_login(organizer)
    url = reverse("notifications:preferences")
    assert selected_channels(organizer) == {"email"}
    assert (
        client.post(
            url, {"action": "channels", "channels": ["email", "telegram"]}
        ).status_code
        == 302
    )
    preference = OrganizerNotificationPreference.objects.get(user=organizer)
    assert selected_channels(organizer, preference) == {"email", "telegram"}
    settings.NOTIFICATION_ENABLED_CHANNELS = ("email",)
    response = client.post(url, {"action": "channels", "channels": ["telegram"]})
    assert response.status_code == 200
    assert set(preference.channels.values_list("channel", flat=True)) == {
        "email",
        "telegram",
    }
    client.post(url, {"action": "clear_channels"})
    preference.refresh_from_db()
    assert selected_channels(organizer, preference) == set()


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_concurrent_saves_create_one_preference(organizer):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.contrib.auth import get_user_model
    from django.db import close_old_connections
    from django.test import Client

    group = Group.objects.create(name="Другая команда")
    OrganizerTeam.objects.create(group=group)
    organizer.groups.add(group)
    team_ids = list(
        OrganizerTeam.objects.filter(group__in=organizer.groups.all()).values_list(
            "pk", flat=True
        )
    )
    snapshot = signing.dumps(sorted(team_ids), salt="notifications.teams")
    barrier = Barrier(2)

    def save():
        close_old_connections()
        client = Client()
        client.force_login(get_user_model().objects.get(pk=organizer.pk))
        barrier.wait(timeout=10)
        response = client.post(
            reverse("notifications:preferences"),
            {"action": "teams", "teams": team_ids, "snapshot": snapshot},
        )
        close_old_connections()
        return response.status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: save(), range(2)))
    assert results == [302, 302]
    assert OrganizerNotificationPreference.objects.filter(user=organizer).count() == 1
