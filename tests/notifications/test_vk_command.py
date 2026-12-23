import json
from io import BytesIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError


def test_send_requires_user_id(monkeypatch):
    monkeypatch.setenv("VK_GROUP_ID", "123")
    monkeypatch.setenv("VK_COMMUNITY_TOKEN", "secret")
    with pytest.raises(CommandError, match="user-id"):
        call_command("check_vk_bot", "send")


def test_permission_uses_explicit_recipient(monkeypatch, capsys):
    monkeypatch.setenv("VK_GROUP_ID", "123")
    monkeypatch.setenv("VK_COMMUNITY_TOKEN", "secret")
    with patch(
        "notifications.management.commands.check_vk_bot.is_messages_allowed",
        return_value=True,
    ) as permission:
        call_command("check_vk_bot", "permission", user_id=456)
    permission.assert_called_once_with("secret", 123, 456)
    assert capsys.readouterr().out.strip() == "1"


def test_listen_reports_private_events_without_message_or_ref(monkeypatch, capsys):
    monkeypatch.setenv("VK_GROUP_ID", "123")
    monkeypatch.setenv("VK_COMMUNITY_TOKEN", "secret")
    payload = {
        "ts": "2",
        "updates": [
            {
                "group_id": 123,
                "type": "message_new",
                "object": {
                    "message": {
                        "from_id": 456,
                        "peer_id": 456,
                        "ref": "private-ref",
                        "text": "private-text",
                    }
                },
            },
            {
                "group_id": 123,
                "type": "message_event",
                "object": {"user_id": 456, "peer_id": 456},
            },
            {
                "group_id": 123,
                "type": "message_event",
                "object": {"user_id": 456, "peer_id": 999},
            },
            {"group_id": 123, "type": "message_new", "object": None},
        ],
    }
    with (
        patch(
            "notifications.management.commands.check_vk_bot.get_long_poll_server",
            return_value={
                "server": "https://example.invalid",
                "key": "secret",
                "ts": "1",
            },
        ),
        patch(
            "notifications.management.commands.check_vk_bot.urlopen",
            side_effect=[BytesIO(json.dumps(payload).encode()), KeyboardInterrupt()],
        ),
    ):
        call_command("check_vk_bot", "listen")
    output = capsys.readouterr().out
    assert "ref: присутствует" in output
    assert output.count("message_event: 456") == 1
    assert "private-ref" not in output
    assert "private-text" not in output


def test_listen_rejects_invalid_response(monkeypatch):
    monkeypatch.setenv("VK_GROUP_ID", "123")
    monkeypatch.setenv("VK_COMMUNITY_TOKEN", "secret")
    with (
        patch(
            "notifications.management.commands.check_vk_bot.get_long_poll_server",
            return_value={
                "server": "https://example.invalid",
                "key": "secret",
                "ts": "1",
            },
        ),
        patch(
            "notifications.management.commands.check_vk_bot.urlopen",
            return_value=BytesIO(b"[]"),
        ),
    ):
        with pytest.raises(CommandError, match="Некорректный ответ"):
            call_command("check_vk_bot", "listen")
