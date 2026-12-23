import io
import json
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs

import pytest

from notifications.vk import (
    VKRequestError,
    get_long_poll_server,
    is_messages_allowed,
    send_message,
)


class Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self):
        return self.payload


@pytest.mark.parametrize(
    ("call", "method", "params", "payload", "expected"),
    [
        (
            lambda: get_long_poll_server("secret", 123),
            "groups.getLongPollServer",
            {"group_id": ["123"]},
            {"server": "https://vk.invalid", "key": "key", "ts": "42"},
            {"server": "https://vk.invalid", "key": "key", "ts": "42"},
        ),
        (
            lambda: is_messages_allowed("secret", 123, 456),
            "messages.isMessagesFromGroupAllowed",
            {"group_id": ["123"], "user_id": ["456"]},
            {"is_allowed": 1},
            True,
        ),
        (
            lambda: send_message("secret", 123, 456, "тест", 789),
            "messages.send",
            {
                "group_id": ["123"],
                "peer_ids": ["456"],
                "message": ["тест"],
                "random_id": ["789"],
            },
            [{"peer_id": 456, "message_id": 12, "conversation_message_id": 13}],
            (12, 13),
        ),
    ],
)
def test_requests(call, method, params, payload, expected):
    with patch(
        "notifications.vk.urlopen",
        return_value=Response(json.dumps({"response": payload}).encode()),
    ) as open_url:
        assert call() == expected
    request = open_url.call_args.args[0]
    assert request.full_url == f"https://api.vk.com/method/{method}"
    assert parse_qs(request.data.decode()) == {
        **params,
        "access_token": ["secret"],
        "v": ["5.199"],
    }
    assert open_url.call_args.kwargs["timeout"] == 10


def test_denied_permission():
    with patch(
        "notifications.vk.urlopen",
        return_value=Response(b'{"response":{"is_allowed":0}}'),
    ):
        assert is_messages_allowed("secret", 123, 456) is False


def test_send_message_serializes_inline_keyboard():
    keyboard = {
        "inline": True,
        "buttons": [
            [
                {
                    "action": {
                        "type": "open_link",
                        "label": "Открыть анкету",
                        "link": "https://example.invalid/admin/",
                    }
                }
            ]
        ],
    }
    with patch(
        "notifications.vk.urlopen",
        return_value=Response(
            b'{"response":[{"peer_id":456,"message_id":1,"conversation_message_id":2}]}'
        ),
    ) as request:
        assert send_message(
            "secret", 123, 456, "🆕 Новая анкета", 789, keyboard=keyboard
        ) == (1, 2)
    params = parse_qs(request.call_args.args[0].data.decode())
    assert json.loads(params["keyboard"][0]) == keyboard


@pytest.mark.parametrize(
    ("payload", "category", "code"),
    [
        (b'{"error":{"error_code":901,"request_params":"secret"}}', "vk", 901),
        (
            b'{"response":[{"peer_id":456,"error":{"code":901,"description":"secret"}}]}',
            "vk",
            901,
        ),
        (
            b'{"response":[{"peer_id":456,"message_id":0,"conversation_message_id":0}]}',
            "invalid_response",
            None,
        ),
        (b'{"response":[]}', "invalid_response", None),
        (b"not json secret", "invalid_response", None),
        (b"{}", "invalid_response", None),
    ],
)
def test_safe_errors(payload, category, code):
    with patch("notifications.vk.urlopen", return_value=Response(payload)):
        with pytest.raises(VKRequestError) as error:
            send_message("secret", 123, 456, "test", 789)
    assert (error.value.method, error.value.category, error.value.code) == (
        "messages.send",
        category,
        code,
    )
    assert "secret" not in str(error.value)


@pytest.mark.parametrize(
    ("failure", "category", "code"),
    [
        (URLError("secret"), "network", None),
        (TimeoutError("secret"), "network", None),
        (HTTPError("https://secret", 403, "secret", {}, io.BytesIO()), "http", 403),
    ],
)
def test_transport_errors(failure, category, code):
    with patch("notifications.vk.urlopen", side_effect=failure):
        with pytest.raises(VKRequestError) as error:
            get_long_poll_server("secret", 123)
    assert (error.value.category, error.value.code) == (category, code)
    assert "secret" not in str(error.value)
