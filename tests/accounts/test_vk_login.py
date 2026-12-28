import json
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import User, VKAttempt, VKIdentity
from notifications.management.commands.run_vk_bot import Command

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def vk_settings(settings):
    settings.VK_GROUP_ID = 123
    settings.VK_COMMUNITY_TOKEN = "test-token"


def attempt_url(name, attempt):
    return reverse(f"accounts:vk_{name}", query={"attempt": attempt.pk})


def confirm_attempt(attempt, vk_id=456):
    command = Command()
    with patch("notifications.management.commands.run_vk_bot.send_keyboard") as send:
        command.process_event(
            {
                "group_id": 123,
                "type": "message_new",
                "object": {
                    "message": {
                        "from_id": vk_id,
                        "peer_id": vk_id,
                        "ref": attempt.token,
                    }
                },
            },
            "test-token",
            123,
        )
        assert send.called
        keyboard = send.call_args.args[4]
        payload = keyboard["buttons"][0][0]["action"]["payload"]
        assert json.loads(payload) == {"action": "confirm", "token": attempt.token}
    with (
        patch("notifications.management.commands.run_vk_bot.answer_event"),
        patch("notifications.management.commands.run_vk_bot.send_keyboard"),
    ):
        command.process_event(
            {
                "group_id": 123,
                "type": "message_event",
                "object": {
                    "user_id": vk_id,
                    "peer_id": vk_id,
                    "event_id": "e",
                    "payload": json.dumps(
                        {"action": "confirm", "token": attempt.token}
                    ),
                },
            },
            "test-token",
            123,
        )


@pytest.mark.parametrize("name", [("Анна", "Романова"), ("", "")])
def test_register_then_login(client, name):
    assert client.post(reverse("accounts:vk_start")).status_code == 302
    attempt = VKAttempt.objects.get()
    confirm_attempt(attempt)
    assert client.post(attempt_url("finish", attempt)).url == attempt_url(
        "register", attempt
    )
    with (
        patch("accounts.vk_views.send_verification_email", return_value=True),
        patch("accounts.vk_views.profile_name_parts", return_value=name) as get_name,
    ):
        response = client.post(
            attempt_url("register", attempt), {"email": "new@example.org"}
        )
        assert response.status_code == 200
        assert "privacy_consent" in response.context["form"].errors
        assert not User.objects.exists()
        response = client.post(
            attempt_url("register", attempt),
            {"email": "new@example.org", "privacy_consent": "on"},
        )
    assert response.url == reverse("accounts:home")
    user = User.objects.get(email="new@example.org")
    get_name.assert_called_once_with(456)
    assert (user.first_name, user.last_name) == name
    assert not user.has_usable_password()
    assert user.email_verified_at is None
    assert user.privacy_consent_at is not None
    assert user.privacy_consent_version == "2"
    assert VKIdentity.objects.get(user=user).vk_user_id == 456
    client.logout()
    client.post(reverse("accounts:vk_start"))
    attempt = VKAttempt.objects.latest("pk")
    confirm_attempt(attempt)
    assert client.post(attempt_url("finish", attempt)).url == reverse("accounts:home")
    assert client.session["_auth_user_id"] == str(user.pk)


@pytest.mark.parametrize("as_string", [False, True])
def test_callback_accepts_vk_payload_and_acknowledges(client, as_string):
    client.post(reverse("accounts:vk_start"))
    attempt = VKAttempt.objects.get()
    attempt.vk_user_id = 456
    attempt.save(update_fields=["vk_user_id"])
    payload = {"action": "confirm", "token": attempt.token}
    event = {
        "group_id": 123,
        "type": "message_event",
        "object": {
            "user_id": 456,
            "peer_id": 456,
            "event_id": "event",
            "payload": json.dumps(payload) if as_string else payload,
        },
    }
    with (
        patch("notifications.management.commands.run_vk_bot.answer_event") as answer,
        patch("notifications.management.commands.run_vk_bot.send_keyboard"),
    ):
        Command().process_event(event, "test-token", 123)
    attempt.refresh_from_db()
    assert attempt.confirmed_at is not None
    assert (attempt.expires_at - attempt.confirmed_at).total_seconds() == 15 * 60
    answer.assert_called_once_with("test-token", "event", 456, 456)
    assert client.post(attempt_url("finish", attempt)).url == attempt_url(
        "register", attempt
    )


def test_expired_callback_is_acknowledged(client):
    client.post(reverse("accounts:vk_start"))
    attempt = VKAttempt.objects.get()
    attempt.vk_user_id = 456
    attempt.expires_at = timezone.now()
    attempt.save(update_fields=["vk_user_id", "expires_at"])
    event = {
        "group_id": 123,
        "type": "message_event",
        "object": {
            "user_id": 456,
            "peer_id": 456,
            "event_id": "event",
            "payload": {"action": "confirm", "token": attempt.token},
        },
    }
    with (
        patch("notifications.management.commands.run_vk_bot.answer_event") as answer,
        patch("notifications.management.commands.run_vk_bot.send_keyboard") as send,
    ):
        Command().process_event(event, "test-token", 123)
    attempt.refresh_from_db()
    assert attempt.confirmed_at is None
    answer.assert_called_once()
    assert "Вернитесь на сайт" in send.call_args.args[3]


def test_attempt_is_session_bound_and_unconfirmed_cannot_login(
    client, django_user_model
):
    from django.test import Client

    client.post(reverse("accounts:vk_start"))
    attempt = VKAttempt.objects.get()
    assert client.post(attempt_url("finish", attempt)).status_code == 403
    confirm_attempt(attempt)
    other = Client()
    assert other.post(attempt_url("finish", attempt)).status_code == 403


def test_unlink_requires_confirmed_email_and_password(client):
    user = User.objects.create_user(email="person@example.org", password=None)
    VKIdentity.objects.create(user=user, vk_user_id=456)
    client.force_login(user)
    client.post(reverse("accounts:vk_unlink"))
    assert VKIdentity.objects.filter(user=user).exists()
    user.set_password("test-password-123")
    user.save(update_fields=["password"])
    client.force_login(user)
    client.post(reverse("accounts:vk_unlink"))
    assert VKIdentity.objects.filter(user=user).exists()
    user.email_verified_at = timezone.now()
    user.save(update_fields=["email_verified_at"])
    client.post(reverse("accounts:vk_unlink"))
    assert not VKIdentity.objects.filter(user=user).exists()


@pytest.mark.parametrize("purpose", ["login", "password"])
@pytest.mark.parametrize("expired", [False, True])
def test_wait_page_uses_correct_return_link(client, purpose, expired):
    if purpose == "password":
        user = User.objects.create_user(email="vk@example.org", password=None)
        VKIdentity.objects.create(user=user, vk_user_id=456)
        client.force_login(user)
    client.post(reverse("accounts:vk_start"), {"purpose": purpose})
    attempt = VKAttempt.objects.get()
    if expired:
        attempt.expires_at = timezone.now()
        attempt.save(update_fields=["expires_at"])
    response = client.get(attempt_url("wait", attempt))
    assert response.status_code == 200
    if purpose == "login":
        assert 'href="/accounts/login/"' in response.text
        assert "Ко входу" in response.text
    else:
        assert 'href="/account/profile/"' in response.text
        assert "К личному кабинету" in response.text
    assert ("data-vk-active" in response.text) is not expired
    assert f'name="purpose" value="{purpose}"' in response.text
    assert "Начать заново" in response.text
    if expired:
        retry = client.post(reverse("accounts:vk_start"), {"purpose": purpose})
        new_attempt = VKAttempt.objects.latest("pk")
        assert new_attempt.pk != attempt.pk
        assert new_attempt.purpose == purpose
        assert retry.url == attempt_url("wait", new_attempt)
    else:
        assert 0 < response.context["remaining_seconds"] <= 300


def test_waiting_status_reports_server_deadline(client):
    from datetime import timedelta

    client.post(reverse("accounts:vk_start"))
    attempt = VKAttempt.objects.latest("pk")
    with patch(
        "accounts.vk_views.timezone.now",
        return_value=attempt.expires_at - timedelta(seconds=75),
    ):
        response = client.get(attempt_url("status", attempt))
    assert response.json() == {"status": "waiting", "remaining_seconds": 75}


def test_password_can_be_set_after_vk_reauthentication(client):
    user = User.objects.create_user(email="vk@example.org", password=None)
    VKIdentity.objects.create(user=user, vk_user_id=456)
    client.force_login(user)
    url = reverse("accounts:vk_set_password")
    password = {
        "new_password1": "Sturdy-dolphin-9289",
        "new_password2": "Sturdy-dolphin-9289",
    }
    assert client.post(url, password).status_code == 403
    client.post(reverse("accounts:vk_start"), {"purpose": "password"})
    attempt = VKAttempt.objects.latest("pk")
    confirm_attempt(attempt)
    assert client.post(attempt_url("finish", attempt)).url == reverse(
        "accounts:profile"
    )
    assert client.post(url, password).url == reverse("accounts:profile")
    user.refresh_from_db()
    assert user.check_password(password["new_password1"])


def test_password_recovery_requires_confirmed_email_for_vk_account():
    from accounts.forms import AccountPasswordResetForm

    user = User.objects.create_user(email="vk@example.org", password=None)
    form = AccountPasswordResetForm()
    assert list(form.get_users(user.email)) == []
    user.email_verified_at = timezone.now()
    user.save(update_fields=["email_verified_at"])
    assert list(form.get_users(user.email)) == []
    VKIdentity.objects.create(user=user, vk_user_id=456)
    assert list(form.get_users(user.email)) == [user]


def test_other_vk_user_cannot_confirm_button(client):
    client.post(reverse("accounts:vk_start"))
    attempt = VKAttempt.objects.get()
    command = Command()
    with patch("notifications.management.commands.run_vk_bot.send_keyboard"):
        command.process_event(
            {
                "group_id": 123,
                "type": "message_new",
                "object": {
                    "message": {"from_id": 456, "peer_id": 456, "ref": attempt.token}
                },
            },
            "test-token",
            123,
        )
    command.process_event(
        {
            "group_id": 123,
            "type": "message_event",
            "object": {
                "user_id": 457,
                "peer_id": 457,
                "payload": json.dumps({"action": "confirm", "token": attempt.token}),
            },
        },
        "test-token",
        123,
    )
    attempt.refresh_from_db()
    assert attempt.confirmed_at is None


def test_old_tab_cannot_continue_new_attempt(client):
    client.post(reverse("accounts:vk_start"))
    old = VKAttempt.objects.latest("pk")
    assert client.get(attempt_url("wait", old)).context["attempt"].pk == old.pk
    client.post(reverse("accounts:vk_start"))
    current = VKAttempt.objects.latest("pk")
    confirm_attempt(current)
    assert client.get(attempt_url("status", old)).json() == {"status": "expired"}
    assert client.post(attempt_url("finish", old)).status_code == 403
    assert client.get(attempt_url("register", old)).status_code == 403
    assert client.get(attempt_url("status", current)).json() == {"status": "confirmed"}


def test_vk_can_change_email_and_delete_only_after_separate_confirmations(
    client, settings
):
    settings.EMAIL_VERIFICATION_REQUIRED = True
    user = User.objects.create_user(email="vk@example.org", password=None)
    binding = VKIdentity.objects.create(user=user, vk_user_id=456)
    client.force_login(user)
    email_url = reverse("accounts:email_change")
    delete_url = reverse("accounts:delete")
    email_data = {"new_email": "updated@example.org"}
    assert client.post(email_url, email_data).status_code == 403
    assert client.post(delete_url).status_code == 403

    client.post(reverse("accounts:vk_start"), {"purpose": "email"})
    email_attempt = VKAttempt.objects.latest("pk")
    confirm_attempt(email_attempt)
    assert client.post(attempt_url("finish", email_attempt)).status_code == 302
    assert client.post(delete_url).status_code == 403
    assert client.get(reverse("accounts:profile")).context["vk_email_verified"]
    assert client.post(email_url, {"new_email": "invalid"}).status_code == 200
    assert client.post(email_url, email_data).status_code == 302
    user.refresh_from_db()
    assert user.pending_email == email_data["new_email"]
    assert client.post(attempt_url("finish", email_attempt)).status_code == 403

    client.post(reverse("accounts:vk_start"), {"purpose": "delete"})
    delete_attempt = VKAttempt.objects.latest("pk")
    confirm_attempt(delete_attempt)
    assert client.post(attempt_url("finish", delete_attempt)).url == delete_url
    assert User.objects.filter(pk=user.pk).exists()
    binding.delete()
    VKIdentity.objects.create(user=user, vk_user_id=456)
    assert client.post(delete_url).status_code == 403

    client.post(reverse("accounts:vk_start"), {"purpose": "delete"})
    delete_attempt = VKAttempt.objects.latest("pk")
    confirm_attempt(delete_attempt)
    assert client.post(attempt_url("finish", delete_attempt)).url == delete_url
    assert client.get(delete_url).context["vk_delete_verified"]
    assert client.post(delete_url).url == reverse("accounts:login")
    assert not User.objects.filter(pk=user.pk).exists()


def test_explicit_command_takes_priority_over_stale_ref(client):
    client.post(reverse("accounts:vk_start"))
    attempt = VKAttempt.objects.latest("pk")
    with patch("notifications.management.commands.run_vk_bot.send_keyboard") as send:
        Command().message(
            {
                "from_id": 456,
                "peer_id": 456,
                "ref": "stale",
                "text": f"ВК-ВХОД {attempt.token}",
            },
            "test-token",
            123,
        )
    assert attempt.code in send.call_args.args[3]


def test_vk_login_requires_active_bot_when_configured(client, settings):
    from django.core.cache import caches

    settings.VK_REQUIRE_BOT_READY = True
    caches["auth"].delete("vk-bot-ready:123")
    start = reverse("accounts:vk_start")
    assert client.post(start).status_code == 503
    assert not VKAttempt.objects.exists()
    Command().poll_received(123)
    assert client.post(start).status_code == 302


@pytest.mark.parametrize("has_ref", [True, False])
def test_menu_requests_confirmation_only_for_the_referenced_attempt(client, has_ref):
    client.post(reverse("accounts:vk_start"))
    attempt = VKAttempt.objects.latest("pk")
    message = {"from_id": 456, "peer_id": 456, "text": "Запросить вход"}
    if has_ref:
        message["ref"] = attempt.token

    with patch("notifications.management.commands.run_vk_bot.send_keyboard") as send:
        Command().message(message, "test-token", 123)

    attempt.refresh_from_db()
    text, keyboard = send.call_args.args[3:5]
    action = keyboard["buttons"][0][0]["action"]
    assert attempt.confirmed_at is None
    if has_ref:
        assert attempt.vk_user_id == 456
        assert attempt.code in text
        assert action["type"] == "callback"
        assert action["label"] == "Войти на сайт с текущим аккаунтом ВК"
        assert json.loads(action["payload"])["token"] == attempt.token
    else:
        assert attempt.vk_user_id is None
        assert "Действующий запрос с сайта не найден" in text
        assert action == {"type": "text", "label": "Запросить вход"}
