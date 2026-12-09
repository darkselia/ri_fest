import pytest
from django.contrib.auth.models import Group
from django.core import signing
from django.urls import reverse

from festivals.models import OrganizerTeam
from notifications.channels import team_enabled
from notifications.models import NotificationSubscription

pytestmark = pytest.mark.django_db


def test_email_detected_from_configuration_and_verification(settings, organizer):
    from django.utils import timezone

    from notifications.channels import available_channels, configured_channels

    settings.SITE_URL = ""
    assert "email" not in configured_channels()
    settings.SITE_URL = "http://localhost:8081"
    assert "email" in configured_channels()
    assert "email" not in available_channels(organizer)
    organizer.email_verified_at = timezone.now()
    assert "email" in available_channels(organizer)
    settings.MAILERS = {}
    assert "email" not in configured_channels()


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
    assert "Подключённые каналы" in response.content.decode()
    assert "Организаторы РИ-фест" not in response.content.decode()
    assert "Подключите канал" in response.content.decode()
    assert client.post(url, {"action": "teams"}).status_code == 409
    member = django_user_model.objects.create_user("member@example.invalid", "password")
    client.force_login(member)
    assert client.get(url).status_code == 403
    assert client.post(url, {"action": "clear_channels"}).status_code == 403


def test_superuser_without_teams_can_manage_notifications(
    client, django_user_model, settings
):
    from django.utils import timezone

    settings.SITE_URL = "http://localhost:8081"
    user = django_user_model.objects.create_superuser(
        "admin@example.invalid", "password", email_verified_at=timezone.now()
    )
    for name in ("Группа А", "Группа Б"):
        group = Group.objects.create(name=name)
        OrganizerTeam.objects.create(group=group)
    teams = list(OrganizerTeam.objects.order_by("pk"))
    client.force_login(user)
    url = reverse("notifications:preferences")
    assert url in client.get(reverse("accounts:profile")).content.decode()
    response = client.get(url)
    assert response.status_code == 200
    assert "Подключённые каналы" in response.content.decode()
    assert "Группа А" in response.content.decode()
    html = response.content.decode()
    assert html.index('id="notification-empty"') < html.index('id="account-title"')
    assert {table["team"].pk for table in response.context["tables"]} == {
        team.pk for team in teams
    }
    response = client.post(
        url,
        {
            "snapshot": response.context["snapshot"],
            "subscriptions": [f"{teams[0].pk}:first_submission:email"],
        },
    )
    assert response.status_code == 302
    assert 'id="notification-empty" hidden' in client.get(url).content.decode()
    assert NotificationSubscription.objects.filter(
        user=user, team=teams[0], event_type="first_submission", channel="email"
    ).exists()
    assert client.post(url, {"action": "teams"}).status_code == 409


def test_team_selection_and_stale_membership(client, organizer, monkeypatch, settings):
    from notifications import channels

    class Channel:
        label = "Email"

        def configured(self):
            return True

        def available(self, user):
            return True

    monkeypatch.setattr(channels, "CHANNELS", {"email": Channel()})
    group = Group.objects.create(name="Другая команда")
    team = OrganizerTeam.objects.create(group=group)
    organizer.groups.add(group)
    current = list(
        OrganizerTeam.objects.filter(group__in=organizer.groups.all()).values_list(
            "pk", flat=True
        )
    )
    snapshot = signing.dumps(
        {"teams": sorted(current), "channels": ["email"]}, salt="notifications.matrix"
    )
    client.force_login(organizer)
    url = reverse("notifications:preferences")
    assert (
        client.post(
            url,
            {
                "subscriptions": [f"{team.pk}:first_submission:email"],
                "snapshot": snapshot,
            },
        ).status_code
        == 302
    )
    other = next(pk for pk in current if pk != team.pk)
    assert not NotificationSubscription.objects.filter(
        user=organizer, team_id=other
    ).exists()
    assert NotificationSubscription.objects.filter(user=organizer, team=team).exists()
    organizer.groups.remove(group)
    assert team_enabled(organizer, other)
    assert not team_enabled(organizer, team.pk)
    organizer.groups.add(group)
    another_group = Group.objects.create(name="Новая команда")
    OrganizerTeam.objects.create(group=another_group)
    organizer.groups.add(another_group)
    response = client.post(
        url,
        {"subscriptions": [f"{team.pk}:first_submission:email"], "snapshot": snapshot},
    )
    assert "Состав групп или каналов изменился" in response.content.decode()
    assert NotificationSubscription.objects.filter(user=organizer, team=team).exists()


def test_multiple_channels_and_unavailable_choice(
    client, organizer, settings, monkeypatch
):
    from notifications import channels

    class Channel:
        def __init__(self, label):
            self.label = label

        def configured(self):
            return True

        def available(self, user):
            return True

    monkeypatch.setattr(
        channels,
        "CHANNELS",
        {"email": Channel("Email"), "telegram": Channel("Telegram")},
    )
    client.force_login(organizer)
    url = reverse("notifications:preferences")
    team = OrganizerTeam.objects.get(group__in=organizer.groups.all())
    snapshot = client.get(url).context["snapshot"]
    assert (
        client.post(
            url,
            {
                "subscriptions": [
                    f"{team.pk}:first_submission:email",
                    f"{team.pk}:repeated_submission:telegram",
                ],
                "snapshot": snapshot,
            },
        ).status_code
        == 302
    )
    assert set(
        NotificationSubscription.objects.filter(user=organizer).values_list(
            "channel", flat=True
        )
    ) == {"email", "telegram"}
    monkeypatch.setattr(channels, "CHANNELS", {"email": Channel("Email")})
    response = client.post(
        url,
        {
            "subscriptions": [f"{team.pk}:first_submission:telegram"],
            "snapshot": snapshot,
        },
    )
    assert response.status_code == 409
    assert set(
        NotificationSubscription.objects.filter(user=organizer).values_list(
            "channel", flat=True
        )
    ) == {
        "email",
        "telegram",
    }
    fresh_snapshot = client.get(url).context["snapshot"]
    client.post(url, {"snapshot": fresh_snapshot})
    assert set(
        NotificationSubscription.objects.filter(user=organizer).values_list(
            "channel", flat=True
        )
    ) == {"telegram"}


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_concurrent_saves_create_one_preference(organizer, monkeypatch, settings):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.contrib.auth import get_user_model
    from django.db import close_old_connections
    from django.test import Client

    from notifications import channels

    class Channel:
        label = "Email"

        def configured(self):
            return True

        def available(self, user):
            return True

    monkeypatch.setattr(channels, "CHANNELS", {"email": Channel()})

    group = Group.objects.create(name="Другая команда")
    OrganizerTeam.objects.create(group=group)
    organizer.groups.add(group)
    team_ids = list(
        OrganizerTeam.objects.filter(group__in=organizer.groups.all()).values_list(
            "pk", flat=True
        )
    )
    snapshot = signing.dumps(
        {"teams": sorted(team_ids), "channels": ["email"]}, salt="notifications.matrix"
    )
    barrier = Barrier(2)

    def save():
        close_old_connections()
        client = Client()
        client.force_login(get_user_model().objects.get(pk=organizer.pk))
        barrier.wait(timeout=10)
        response = client.post(
            reverse("notifications:preferences"),
            {"subscriptions": [f"{team_ids[0]}:updated:email"], "snapshot": snapshot},
        )
        close_old_connections()
        return response.status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: save(), range(2)))
    assert results == [302, 302]
    assert NotificationSubscription.objects.filter(user=organizer).count() == 1
