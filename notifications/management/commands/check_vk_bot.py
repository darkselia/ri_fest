import json
import os
import time
from secrets import randbelow
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from django.core.management.base import BaseCommand, CommandError

from notifications.vk import (
    VKRequestError,
    get_long_poll_server,
    is_messages_allowed,
    send_message,
)


class Command(BaseCommand):
    help = "Проверить сообщения тестового сообщества ВКонтакте."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("listen", "permission", "send"))
        parser.add_argument("--user-id", type=int)

    def handle(self, *args, **options):
        token = os.environ.get("VK_COMMUNITY_TOKEN", "").strip()
        try:
            group_id = int(os.environ.get("VK_GROUP_ID", ""))
            if group_id <= 0 or not token:
                raise ValueError
        except ValueError:
            raise CommandError("Укажите VK_GROUP_ID и VK_COMMUNITY_TOKEN.") from None

        action = options["action"]
        user_id = options["user_id"]
        if action != "listen" and (user_id is None or user_id <= 0):
            raise CommandError("Укажите положительный --user-id.")
        try:
            if action == "listen":
                self.listen(token, group_id)
            elif action == "permission":
                self.stdout.write(
                    str(int(is_messages_allowed(token, group_id, user_id)))
                )
            else:
                result = send_message(
                    token,
                    group_id,
                    user_id,
                    "РИ-фест. Проверка уведомлений ВКонтакте",
                    randbelow(2**31 - 1) + 1,
                )
                self.stdout.write(f"Сообщение отправлено: {result[0]}, {result[1]}")
        except VKRequestError as exc:
            raise CommandError(str(exc)) from None
        except KeyboardInterrupt:
            self.stdout.write("Опрос остановлен.")

    def listen(self, token, group_id):
        server = get_long_poll_server(token, group_id)
        ts = server["ts"]
        failures = 0
        self.stdout.write("Ожидание событий сообщества.")
        while True:
            query = urlencode(
                {"act": "a_check", "key": server["key"], "ts": ts, "wait": 20}
            )
            try:
                with urlopen(server["server"] + "?" + query, timeout=30) as response:
                    data = json.load(response)
            except (HTTPError, URLError, OSError, ValueError):
                failures += 1
                if failures >= 3:
                    raise CommandError("Не удалось получить события VK.") from None
                time.sleep(2)
                continue
            failures = 0
            if not isinstance(data, dict):
                raise CommandError("Некорректный ответ Long Poll.")
            if data.get("failed") == 1:
                ts = data.get("ts")
                if ts is None:
                    raise CommandError("Некорректный ответ Long Poll.")
                self.stdout.write("Возможен пропуск событий.")
                continue
            if data.get("failed") in (2, 3):
                reset_cursor = data["failed"] == 3
                server = get_long_poll_server(token, group_id)
                if reset_cursor:
                    ts = server["ts"]
                    self.stdout.write("Возможен пропуск событий.")
                continue
            if "ts" not in data or not isinstance(data.get("updates"), list):
                raise CommandError("Некорректный ответ Long Poll.")
            ts = data["ts"]
            self.poll_received(group_id)
            for event in data["updates"]:
                self.process_event(event, token, group_id)

    def poll_received(self, group_id):
        pass

    def process_event(self, event, token, group_id):
        if not isinstance(event, dict) or event.get("group_id") != group_id:
            return
        event_type = event.get("type", "")
        event_object = event.get("object")
        if not isinstance(event_object, dict):
            return
        if event_type == "message_new":
            message = event_object.get("message")
            if not isinstance(message, dict):
                return
            sender = message.get("from_id")
            if (
                isinstance(sender, int)
                and sender > 0
                and message.get("peer_id") == sender
            ):
                self.stdout.write(f"message_new: {sender}")
                self.stdout.write(
                    "ref: присутствует" if message.get("ref") else "ref: отсутствует"
                )
        elif event_type == "message_event":
            sender = event_object.get("user_id")
            if (
                type(sender) is int
                and sender > 0
                and event_object.get("peer_id") == sender
            ):
                self.stdout.write(f"message_event: {sender}")
        elif event_type in ("message_allow", "message_deny"):
            self.stdout.write(event_type)
