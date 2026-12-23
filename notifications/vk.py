import json
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache, caches
from redis.exceptions import RedisError


class VKRequestError(Exception):
    def __init__(self, method, category, code=None):
        self.method = method
        self.category = category
        self.code = code if type(code) is int else None
        message = f"{method}: {category}"
        if self.code is not None:
            message += f" ({self.code})"
        super().__init__(message)


def _request(method, token, params):
    body = urlencode({**params, "access_token": token, "v": "5.199"}).encode()
    request = Request(f"https://api.vk.com/method/{method}", data=body)
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read())
    except HTTPError as exc:
        raise VKRequestError(method, "http", exc.code) from None
    except (URLError, TimeoutError, socket.timeout, OSError):
        raise VKRequestError(method, "network") from None
    except (ValueError, UnicodeDecodeError):
        raise VKRequestError(method, "invalid_response") from None

    if not isinstance(payload, dict):
        raise VKRequestError(method, "invalid_response")
    if "error" in payload:
        error = payload["error"]
        code = error.get("error_code") if isinstance(error, dict) else None
        raise VKRequestError(method, "vk", code)
    if "response" not in payload:
        raise VKRequestError(method, "invalid_response")
    return payload["response"]


def get_long_poll_server(token, group_id):
    method = "groups.getLongPollServer"
    result = _request(method, token, {"group_id": group_id})
    if not isinstance(result, dict) or any(
        not isinstance(result.get(field), str) or not result[field]
        for field in ("server", "key", "ts")
    ):
        raise VKRequestError(method, "invalid_response")
    return {field: result[field] for field in ("server", "key", "ts")}


def is_messages_allowed(token, group_id, user_id):
    method = "messages.isMessagesFromGroupAllowed"
    result = _request(method, token, {"group_id": group_id, "user_id": user_id})
    if not isinstance(result, dict) or type(result.get("is_allowed")) is not int:
        raise VKRequestError(method, "invalid_response")
    if result["is_allowed"] not in (0, 1):
        raise VKRequestError(method, "invalid_response")
    return bool(result["is_allowed"])


def send_message(token, group_id, user_id, text, random_id, *, keyboard=None):
    method = "messages.send"
    params = {
        "group_id": group_id,
        "peer_ids": user_id,
        "message": text,
        "random_id": random_id,
    }
    if keyboard is not None:
        params["keyboard"] = json.dumps(keyboard, ensure_ascii=False)
    result = _request(method, token, params)
    if not isinstance(result, list) or len(result) != 1:
        raise VKRequestError(method, "invalid_response")
    item = result[0]
    if not isinstance(item, dict) or item.get("peer_id") != user_id:
        raise VKRequestError(method, "invalid_response")
    if "error" in item:
        error = item["error"]
        code = error.get("code") if isinstance(error, dict) else None
        raise VKRequestError(method, "vk", code)
    message_id = item.get("message_id")
    conversation_id = item.get("conversation_message_id")
    if (
        type(message_id) is not int
        or type(conversation_id) is not int
        or min(message_id, conversation_id) < 0
        or max(message_id, conversation_id) == 0
    ):
        raise VKRequestError(method, "invalid_response")
    return message_id, conversation_id


def send_keyboard(token, group_id, user_id, text, keyboard, random_id):
    return _request(
        "messages.send",
        token,
        {
            "group_id": group_id,
            "peer_id": user_id,
            "message": text,
            "random_id": random_id,
            "keyboard": json.dumps(keyboard, ensure_ascii=False),
        },
    )


def vk_bot_ready():
    if not settings.VK_GROUP_ID or not settings.VK_COMMUNITY_TOKEN:
        return False
    if not settings.VK_REQUIRE_BOT_READY:
        return True
    try:
        return bool(caches["auth"].get(f"vk-bot-ready:{settings.VK_GROUP_ID}"))
    except (OSError, RedisError):
        return False


def answer_event(token, event_id, user_id, peer_id):
    return _request(
        "messages.sendMessageEventAnswer",
        token,
        {"event_id": event_id, "user_id": user_id, "peer_id": peer_id},
    )


def profile_name_parts(user_id):
    if not settings.VK_COMMUNITY_TOKEN:
        return "", ""
    cache_key = f"vk-profile-name-parts:{settings.VK_GROUP_ID}:{user_id}"
    name = cache.get(cache_key)
    if name is not None:
        return name
    try:
        profiles = _request(
            "users.get", settings.VK_COMMUNITY_TOKEN, {"user_ids": user_id}
        )
    except VKRequestError:
        profiles = []
    name = ("", "")
    if isinstance(profiles, list) and profiles and isinstance(profiles[0], dict):
        profile = profiles[0]
        if profile.get("id") == user_id and not profile.get("deactivated"):
            first_name = profile.get("first_name")
            last_name = profile.get("last_name")
            name = (
                first_name.strip() if isinstance(first_name, str) else "",
                last_name.strip() if isinstance(last_name, str) else "",
            )
    cache.set(cache_key, name, 3600 if any(name) else 60)
    return name


def profile_name(user_id):
    return (
        " ".join(filter(None, profile_name_parts(user_id)))
        or f"Профиль VK ID {user_id}"
    )
