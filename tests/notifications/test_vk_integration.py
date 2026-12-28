from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from accounts.models import User, VKIdentity
from festivals.models import OrganizerTeam
from notifications.channels import VKChannel
from notifications.management.commands.run_vk_bot import Command
from notifications.models import NotificationSubscription
from notifications.vk import VKRequestError

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def vk_settings(settings):
    settings.VK_GROUP_ID = 123
    settings.VK_COMMUNITY_TOKEN = "secret"
    settings.SITE_URL = "http://localhost:8081"


def test_linked_profile_uses_only_notification_checkboxes(client):
    user = User.objects.create_superuser(
        "admin@example.org", "password", email_verified_at=timezone.now()
    )
    VKIdentity.objects.create(user=user, vk_user_id=456)
    team = OrganizerTeam.objects.create(
        group=Group.objects.create(name="Тестовая группа ВК")
    )
    client.force_login(user)
    with patch("notifications.vk.profile_name", return_value="Анна Романова") as name:
        assert "Анна Романова" in client.get(reverse("accounts:profile")).text
        name.assert_called_once_with(456)
    url = reverse("notifications:preferences")
    with patch("notifications.views.profile_name", return_value="Анна Романова"):
        response = client.get(url)
        assert "Анна Романова" in response.text
        assert "vk" in response.context["channels"]
        assert not NotificationSubscription.objects.filter(user=user).exists()
        client.post(
            url,
            {
                "snapshot": response.context["snapshot"],
                "subscriptions": [f"{team.pk}:updated:vk"],
            },
        )
        assert NotificationSubscription.objects.filter(
            user=user, channel="vk", team=team
        ).exists()
        response = client.get(url)
        client.post(url, {"snapshot": response.context["snapshot"]})
        assert not NotificationSubscription.objects.filter(user=user).exists()
        assert VKChannel().available(user)
    client.post(reverse("accounts:vk_unlink"))
    assert not VKChannel().available(user)


def test_vk_recipient_error_does_not_unlink_profile():
    user = User.objects.create_user("person@example.org", "password")
    identity = VKIdentity.objects.create(user=user, vk_user_id=456)
    event = SimpleNamespace(application_id=12, event_type="updated")
    notice = SimpleNamespace(
        title="Изменение анкеты",
        subtitle="Данные анкеты изменились.",
        festival="Тестовый фестиваль",
        template="Заявка участника",
        participant="Тестовый пользователь",
        changed_fields="Комментарий",
        event_date="22.12.2026, 22:00",
        url="https://example.invalid/admin/",
    )
    delivery = SimpleNamespace(
        recipient=user, vk_identity_id=identity.pk, event=event, pk=20
    )
    with (
        patch("notifications.channels.describe_application_event", return_value=notice),
        patch(
            "notifications.vk.send_message",
            side_effect=VKRequestError("messages.send", "vk", 901),
        ),
        pytest.raises(VKRequestError),
    ):
        VKChannel().send_dispatch(None, [delivery])
    assert VKIdentity.objects.filter(pk=identity.pk).exists()
    assert VKChannel().available(user)


@pytest.mark.parametrize("message_text", ["Привет", "Запросить код", ""])
def test_bot_replies_to_unrecognized_private_messages_and_restores_menu(message_text):
    with patch("notifications.management.commands.run_vk_bot.send_keyboard") as send:
        Command().process_event(
            {
                "group_id": 123,
                "type": "message_new",
                "object": {
                    "message": {"from_id": 456, "peer_id": 456, "text": message_text}
                },
            },
            "secret",
            123,
        )
    send.assert_called_once()
    assert "напишите организаторам лично" in send.call_args.args[3]
    assert send.call_args.args[4] == {
        "one_time": False,
        "buttons": [[{"action": {"type": "text", "label": "Запросить вход"}}]],
    }
