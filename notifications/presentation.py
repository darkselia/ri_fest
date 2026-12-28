from dataclasses import dataclass
from zoneinfo import ZoneInfo

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from applications.models import Application

from .models import NotificationEvent, PersonalEvent


@dataclass(frozen=True)
class ApplicationNotice:
    title: str
    subtitle: str
    festival: str
    template: str
    participant: str
    participant_email: str
    status: Application.Status
    event_date: str
    changed_fields: str
    url: str


def describe_application_event(deliveries):
    event = deliveries[0].event
    app = event.application
    festival = app.festival.name
    types = NotificationEvent.Type
    organizer = any(
        item.event.actor_id not in (None, app.owner_id) for item in deliveries
    )
    title, subtitle = {
        types.FIRST_SUBMISSION: (
            "Новая анкета на фестиваль",
            f"Организатор создал анкету на фестиваль «{festival}»."
            if organizer
            else f"Участник отправил анкету на фестиваль «{festival}».",
        ),
        types.REPEATED_SUBMISSION: (
            "Повторная отправка анкеты",
            f"Анкета на фестиваль «{festival}» отправлена повторно.",
        ),
        types.UPDATED: (
            "Изменение анкеты",
            f"Данные анкеты на фестиваль «{festival}» изменились."
            if organizer or not event.actor_id
            else f"Участник изменил данные анкеты на фестиваль «{festival}».",
        ),
        types.WITHDRAWN: (
            "Отзыв анкеты",
            f"Анкета на фестиваль «{festival}» отозвана.",
        ),
        types.RESTORED: (
            "Восстановление участия",
            f"Участие в фестивале «{festival}» восстановлено.",
        ),
    }[event.event_type]
    changed_fields = ", ".join(
        dict.fromkeys(
            item["field"] for delivery in deliveries for item in delivery.event.changes
        )
    )
    festival_zone = app.festival.timezone
    event_time = timezone.localtime(
        deliveries[-1].event.created_at, ZoneInfo(festival_zone)
    )
    return ApplicationNotice(
        title=title,
        subtitle=subtitle,
        festival=festival,
        template=app.template.name,
        participant=app.owner.get_full_name().strip() or app.owner.email,
        participant_email=app.owner.email,
        status=Application.Status.WITHDRAWN
        if event.event_type == types.WITHDRAWN
        else Application.Status.ACTIVE,
        event_date=f"{event_time:%d.%m.%Y, %H:%M} ({festival_zone})",
        changed_fields=changed_fields or "Нет сведений об изменённых вопросах",
        url=settings.SITE_URL
        + reverse("admin:applications_application_change", args=[app.pk]),
    )


def describe_personal_event(event):
    app = event.application
    festival = app.festival
    title = PersonalEvent(event.event_type).label
    if event.event_type == PersonalEvent.FESTIVAL_SOON:
        title = (
            "Фестиваль начинается завтра"
            if event.changes["days"] == 1
            else "До фестиваля осталась неделя"
        )
        details = f"Фестиваль пройдёт с {festival.start_date:%d.%m.%Y} по {festival.end_date:%d.%m.%Y}."
        emoji = "🎉"
    else:
        details = f"Форма анкеты изменилась. Дополните или исправьте ответы. Шаблон «{app.template.name}»."
        emoji = "✏️"
    return (
        title,
        details,
        festival.name,
        settings.SITE_URL + reverse("applications:detail", args=[app.pk]),
        emoji,
    )
