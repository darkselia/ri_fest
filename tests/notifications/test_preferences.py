import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from festivals.models import OrganizerTeam
from notifications.models import NotificationSubscription

pytestmark = pytest.mark.django_db


def test_email_detected_from_configuration_and_verification(settings, organizer):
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
    assert "нужен доступный канал доставки" in response.content.decode()
    assert client.post(url, {"action": "teams"}).status_code == 409
    member = django_user_model.objects.create_user("member@example.invalid", "password")
    client.force_login(member)
    assert client.get(url).status_code == 200
    assert client.post(url, {"action": "clear_channels"}).status_code == 409


def test_superuser_without_teams_can_manage_notifications(
    client, django_user_model, settings
):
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
    assert '<div id="notification-empty">' in response.text
    assert {
        table["team"].pk for table in response.context["tables"] if table["team"]
    } == {team.pk for team in teams}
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


def test_autosave_returns_snapshot_for_next_change(client, organizer, settings):
    settings.SITE_URL = "http://localhost:8081"
    organizer.email_verified_at = timezone.now()
    organizer.save(update_fields=["email_verified_at"])
    team = OrganizerTeam.objects.get(group__in=organizer.groups.all())
    client.force_login(organizer)
    url = reverse("notifications:preferences")
    snapshot = client.get(url).context["snapshot"]
    value = f"{team.pk}:updated:email"
    saved = client.post(
        url,
        {"snapshot": snapshot, "subscriptions": [value]},
        HTTP_ACCEPT="application/json",
    )
    assert saved.status_code == 200
    stale = client.post(url, {"snapshot": snapshot}, HTTP_ACCEPT="application/json")
    assert stale.status_code == 409
    assert NotificationSubscription.objects.filter(
        user=organizer, event_type="updated"
    ).exists()
    removed = client.post(
        url, {"snapshot": saved.json()["snapshot"]}, HTTP_ACCEPT="application/json"
    )
    assert removed.status_code == 200
    assert not NotificationSubscription.objects.filter(user=organizer).exists()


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
    client.force_login(organizer)
    url = reverse("notifications:preferences")
    snapshot = client.get(url).context["snapshot"]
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
    snapshot = client.get(url).context["snapshot"]
    organizer.groups.remove(group)
    response = client.get(url)
    assert [
        table["team"].pk for table in response.context["tables"] if table["team"]
    ] == [other]
    current_token = response.context["snapshot"]
    assert (
        client.post(
            url,
            {
                "subscriptions": [f"{team.pk}:first_submission:email"],
                "snapshot": current_token,
            },
        ).status_code
        == 409
    )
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
def test_concurrent_saves_reject_one_stale_preference(client, organizer, settings):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.contrib.auth import get_user_model
    from django.db import close_old_connections
    from django.test import Client

    settings.SITE_URL = "http://localhost:8081"
    organizer.email_verified_at = timezone.now()
    organizer.save(update_fields=["email_verified_at"])
    team = OrganizerTeam.objects.get(group__in=organizer.groups.all())
    client.force_login(organizer)
    url = reverse("notifications:preferences")
    snapshot = client.get(url).context["snapshot"]
    barrier = Barrier(2)

    def save(event_type):
        close_old_connections()
        try:
            tab = Client()
            tab.force_login(get_user_model().objects.get(pk=organizer.pk))
            barrier.wait(timeout=10)
            return tab.post(
                url,
                {
                    "subscriptions": [f"{team.pk}:{event_type}:email"],
                    "snapshot": snapshot,
                },
            ).status_code
        finally:
            close_old_connections()

    events = ["updated", "withdrawn"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(save, events))
    assert sorted(results) == [302, 409]
    assert (
        NotificationSubscription.objects.get(user=organizer).event_type
        == events[results.index(302)]
    )


def test_stale_tab_shows_current_selection_and_preserves_unchanged_rows(
    client, organizer, settings
):
    settings.SITE_URL = "http://localhost:8081"
    organizer.email_verified_at = timezone.now()
    organizer.save(update_fields=["email_verified_at"])
    team = OrganizerTeam.objects.get(group__in=organizer.groups.all())
    existing = NotificationSubscription.objects.create(
        user=organizer, team=team, event_type="updated", channel="email"
    )
    client.force_login(organizer)
    url = reverse("notifications:preferences")
    first = client.get(url).context["snapshot"]
    second = client.get(url).context["snapshot"]
    selection = [f"{team.pk}:updated:email", f"{team.pk}:withdrawn:email"]
    assert (
        client.post(url, {"snapshot": first, "subscriptions": selection}).status_code
        == 302
    )
    conflict = client.post(url, {"snapshot": second, "subscriptions": []})
    assert conflict.status_code == 409
    assert "Настройки уже изменились" in conflict.text
    assert {
        cell["value"]
        for row in next(table for table in conflict.context["tables"] if table["team"])[
            "rows"
        ]
        for cell in row["cells"]
        if cell["checked"]
    } == set(selection)
    assert (
        client.post(
            url,
            {"snapshot": conflict.context["snapshot"], "subscriptions": selection[:1]},
        ).status_code
        == 302
    )
    assert NotificationSubscription.objects.get(user=organizer).pk == existing.pk


@pytest.mark.postgres
@pytest.mark.django_db(transaction=True)
def test_get_preferences_does_not_wait_for_user_lock(
    client, organizer, django_user_model
):
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections, connection, transaction

    client.force_login(organizer)
    url = reverse("notifications:preferences")

    def read():
        close_old_connections()
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '1s'")
                return client.get(url).status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as executor, transaction.atomic():
        django_user_model.objects.select_for_update().get(pk=organizer.pk)
        assert executor.submit(read).result(timeout=10) == 200


def test_member_can_save_only_the_two_personal_types(
    client, django_user_model, settings
):
    settings.SITE_URL = "http://localhost:8081"
    user = django_user_model.objects.create_user(
        "member-subscriptions@example.invalid",
        "synthetic-password",
        email_verified_at=timezone.now(),
    )
    client.force_login(user)
    url = reverse("notifications:preferences")
    page = client.get(url)
    assert page.status_code == 200
    assert [row["label"] for row in page.context["tables"][0]["rows"]] == [
        "Фестиваль скоро начнётся",
        "Форма анкеты изменилась",
    ]
    assert len(page.context["tables"]) == 1
    snapshot = page.context["snapshot"]
    assert (
        client.post(
            url, {"snapshot": snapshot, "subscriptions": ["personal:updated:email"]}
        ).status_code
        == 409
    )
    selected = ["personal:festival_soon:email", "personal:form_changed:email"]
    assert (
        client.post(
            url,
            {"snapshot": snapshot, "subscriptions": selected},
            HTTP_ACCEPT="application/json",
        ).status_code
        == 200
    )
    assert set(
        NotificationSubscription.objects.filter(user=user, team=None).values_list(
            "event_type", flat=True
        )
    ) == {
        "festival_soon",
        "form_changed",
    }
