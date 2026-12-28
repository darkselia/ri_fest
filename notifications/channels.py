from django.conf import settings
from django.utils.text import Truncator

from accounts.models import VKIdentity

from .models import NotificationEvent, PersonalEvent
from .presentation import describe_application_event, describe_personal_event


class EmailChannel:
    label = "Электронная почта"

    def configured(self):
        return bool(
            settings.SITE_URL and settings.MAILERS.get("default", {}).get("BACKEND")
        )

    def available(self, user):
        return bool(user.email_verified_at)

    def send_dispatch(self, dispatch, deliveries):
        from .email import build_email

        return build_email(deliveries, dispatch_id=dispatch.pk).send()


class VKChannel:
    label = "ВКонтакте"

    def configured(self):
        return bool(
            settings.VK_GROUP_ID and settings.VK_COMMUNITY_TOKEN and settings.SITE_URL
        )

    def available(self, user):
        return VKIdentity.objects.filter(user=user).exists()

    def send_dispatch(self, dispatch, deliveries):
        from .vk import send_message

        delivery = deliveries[0]
        binding = VKIdentity.objects.select_for_update().get(
            pk=delivery.vk_identity_id,
            user=delivery.recipient,
        )
        text, url = vk_content(deliveries)
        send_message(
            settings.VK_COMMUNITY_TOKEN,
            settings.VK_GROUP_ID,
            binding.vk_user_id,
            text,
            (delivery.pk - 1) % (2**31 - 1) + 1,
            keyboard={
                "inline": True,
                "buttons": [
                    [
                        {
                            "action": {
                                "type": "open_link",
                                "label": "Открыть анкету",
                                "link": url,
                            }
                        }
                    ]
                ],
            },
        )
        return True


def vk_content(deliveries):
    event = deliveries[0].event
    if event.event_type in PersonalEvent.values:
        title, details, festival, url, emoji = describe_personal_event(event)
        return f"{emoji} {title}\n\nФестиваль: {festival}\n{details}", url
    notice = describe_application_event(deliveries)
    types = NotificationEvent.Type
    emoji = {
        types.FIRST_SUBMISSION: "🆕",
        types.REPEATED_SUBMISSION: "🔁",
        types.UPDATED: "✏️",
        types.WITHDRAWN: "↩️",
        types.RESTORED: "✅",
    }[event.event_type]
    details = (
        f"Изменено: {Truncator(notice.changed_fields).chars(1800)}"
        if event.event_type == types.UPDATED
        else f"Статус при событии: {notice.status.label}"
    )
    lines = [
        f"{emoji} {notice.title}",
        "",
        notice.subtitle,
        "",
        f"Фестиваль: {notice.festival}",
        f"Шаблон анкеты: {notice.template}",
        f"Участник: {notice.participant}",
    ]
    if event.event_type in (types.FIRST_SUBMISSION, types.REPEATED_SUBMISSION):
        lines.append(f"Email: {notice.participant_email}")
    lines.extend(
        (
            f"Анкета №{event.application_id}",
            details,
            f"Дата события: {notice.event_date}",
        )
    )
    return "\n".join(lines), notice.url


CHANNELS = {"email": EmailChannel(), "vk": VKChannel()}


def configured_channels():
    return {code: channel for code, channel in CHANNELS.items() if channel.configured()}


def available_channels(user):
    return {
        code: channel
        for code, channel in configured_channels().items()
        if channel.available(user)
    }
