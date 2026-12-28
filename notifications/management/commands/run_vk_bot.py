import json
import logging
from datetime import timedelta
from secrets import randbelow

from django.core.cache import caches
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.utils import timezone
from redis.exceptions import RedisError

from accounts.models import VKAttempt, VKIdentity
from notifications.management.commands.check_vk_bot import Command as DiagnosticCommand
from notifications.vk import VKRequestError, answer_event, send_keyboard

logger = logging.getLogger(__name__)
EXPIRED_MESSAGE = "Этот запрос уже недействителен. Вернитесь на сайт и начните заново."

LOGIN_REQUEST = "Запросить вход"
LOGIN_MENU = {
    "one_time": False,
    "buttons": [[{"action": {"type": "text", "label": LOGIN_REQUEST}}]],
}
NO_LOGIN_REQUEST = "Действующий запрос с сайта не найден. Попробуйте снова. "
HELP_MESSAGE = (
    "Я бот и понимаю только запросы с сайта. "
    "По остальным вопросам напишите организаторам лично."
)


class Command(DiagnosticCommand):
    help = "Получать события бота сообщества ВКонтакте."

    def add_arguments(self, parser):
        pass

    def handle(self, *args, **options):
        from django.conf import settings

        if connection.vendor != "postgresql":
            raise CommandError("Для обработчика ВКонтакте требуется PostgreSQL.")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_try_advisory_lock(%s, %s)", [8539, settings.VK_GROUP_ID]
            )
            if not cursor.fetchone()[0]:
                raise CommandError("Обработчик этого сообщества уже запущен.")
        options.update(action="listen", user_id=None)
        try:
            return super().handle(*args, **options)
        finally:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_unlock(%s, %s)", [8539, settings.VK_GROUP_ID]
                )

    def poll_received(self, group_id):
        try:
            caches["auth"].set(f"vk-bot-ready:{group_id}", True, timeout=60)
        except (OSError, RedisError):
            logger.warning("Не удалось обновить состояние готовности бота ВКонтакте.")

    def process_event(self, event, token, group_id):
        if not isinstance(event, dict) or event.get("group_id") != group_id:
            return
        obj = event.get("object")
        if not isinstance(obj, dict):
            return
        event_type = event.get("type")
        try:
            if event_type == "message_new":
                self.message(obj.get("message"), token, group_id)
            elif event_type == "message_event":
                self.callback(obj, token, group_id)
        except VKRequestError as error:
            logger.warning("VK bot API error: %s", error)

    def message(self, message, token, group_id):
        if not isinstance(message, dict) or message.get("out"):
            return
        sender = message.get("from_id")
        if type(sender) is not int or sender <= 0 or message.get("peer_id") != sender:
            return
        ref = message.get("ref", "")
        text = message.get("text", "")
        explicit = isinstance(text, str) and text.startswith("ВК-ВХОД ")
        if explicit:
            ref = text.removeprefix("ВК-ВХОД ").strip()
        attempt = self.match_attempt(ref, sender)
        if attempt is None:
            reply = HELP_MESSAGE
            if explicit:
                reply = EXPIRED_MESSAGE
            elif text == LOGIN_REQUEST:
                reply = NO_LOGIN_REQUEST
            send_keyboard(
                token,
                group_id,
                sender,
                reply,
                LOGIN_MENU,
                randbelow(2**31 - 1) + 1,
            )
            return
        labels = {
            "login": "Войти на сайт с текущим аккаунтом ВК",
            "link": "Подключить аккаунт ВК к РИ-фесту",
            "notification": "Подключить уведомления РИ-феста",
            "password": "Подтвердить установку пароля РИ-феста",
            "email": "Подтвердить смену почты в РИ-фесте",
            "delete": "Подтвердить запрос на удаление аккаунта РИ-феста",
        }
        label = labels[attempt.purpose]
        keyboard = {
            "inline": True,
            "buttons": [
                [
                    {
                        "action": {
                            "type": "callback",
                            "label": label,
                            "payload": json.dumps({"action": "confirm", "token": ref}),
                        }
                    }
                ]
            ],
        }
        send_keyboard(
            token,
            group_id,
            sender,
            f"Номер запроса на сайте: {attempt.code}. Сверьте номер и подтвердите действие.",
            keyboard,
            randbelow(2**31 - 1) + 1,
        )

    @transaction.atomic
    def match_attempt(self, ref, sender):
        if not isinstance(ref, str) or not ref or len(ref) > 64:
            return None
        attempt = VKAttempt.objects.select_for_update().filter(token=ref).first()
        if (
            not attempt
            or not attempt.available
            or attempt.confirmed_at
            or attempt.vk_user_id not in (None, sender)
        ):
            return None
        if (
            attempt.purpose in ("password", "email", "delete")
            and not VKIdentity.objects.filter(
                user_id=attempt.user_id, vk_user_id=sender
            ).exists()
        ):
            return None
        attempt.vk_user_id = sender
        attempt.save(update_fields=["vk_user_id"])
        return attempt

    def callback(self, obj, token, group_id):
        sender = obj.get("user_id")
        if type(sender) is not int or sender <= 0 or obj.get("peer_id") != sender:
            return
        payload = obj.get("payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = None
        if obj.get("event_id"):
            try:
                answer_event(token, obj["event_id"], sender, sender)
            except VKRequestError as error:
                logger.warning("VK button acknowledgement failed: %s", error)
        if (
            not isinstance(payload, dict)
            or payload.get("action") != "confirm"
            or not isinstance(payload.get("token"), str)
        ):
            return
        with transaction.atomic():
            attempt = (
                VKAttempt.objects.select_for_update()
                .filter(token=payload["token"], vk_user_id=sender)
                .first()
            )
            if attempt is None:
                return
            if not attempt.available:
                reply = EXPIRED_MESSAGE
            elif attempt.confirmed_at:
                return
            else:
                attempt.confirmed_at = timezone.now()
                duration = 15 if attempt.purpose == "login" else 5
                attempt.expires_at = attempt.confirmed_at + timedelta(minutes=duration)
                attempt.save(update_fields=["confirmed_at", "expires_at"])
                reply = "Подтверждение получено. Вернитесь на сайт РИ-феста."
        send_keyboard(
            token,
            group_id,
            sender,
            reply,
            LOGIN_MENU,
            randbelow(2**31 - 1) + 1,
        )
