from zoneinfo import ZoneInfo

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from applications.models import Application
from content.email import email_message

from .models import NotificationEvent


def build_email(deliveries, *, dispatch_id=None):
    first = deliveries[0]
    event = first.event
    app = event.application
    festival = app.festival.name
    event_type = event.event_type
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
    }[event_type]
    changed_fields = (
        ", ".join(
            dict.fromkeys(
                item["field"]
                for delivery in deliveries
                for item in delivery.event.changes
            )
        )
        or "Нет сведений об изменённых вопросах"
    )
    participant = app.owner.get_full_name().strip() or app.owner.email
    actors = ", ".join(
        dict.fromkeys(
            item.event.actor.get_full_name().strip() or item.event.actor.email
            for item in deliveries
            if item.event.actor_id and item.event.actor_id != app.owner_id
        )
    )
    festival_zone = app.festival.timezone
    event_time = timezone.localtime(
        deliveries[-1].event.created_at, ZoneInfo(festival_zone)
    )
    event_date = f"{event_time:%d.%m.%Y, %H:%M} ({festival_zone})"
    status = (
        Application.Status.WITHDRAWN
        if event_type == types.WITHDRAWN
        else Application.Status.ACTIVE
    )
    link = settings.SITE_URL + reverse(
        "admin:applications_application_change", args=[app.pk]
    )
    action = (
        "Изменения анкеты"
        if event_type == types.UPDATED
        else event.get_event_type_display()
    )
    lines = [
        "Здравствуйте!",
        "",
        subtitle,
        "",
        f"Фестиваль: {festival}",
        f"Аккаунт участника: {participant}",
    ]
    if actors:
        lines.append(f"Организатор: {actors}")
    if event_type in (types.FIRST_SUBMISSION, types.REPEATED_SUBMISSION):
        lines.append(f"Email: {app.owner.email}")
    if event_type == types.UPDATED:
        lines.append(f"Изменено: {changed_fields}")
    else:
        lines.append(f"Статус при событии: {status.label}")
    lines.extend([f"Дата события: {event_date}", "", f"Открыть анкету: {link}"])
    return email_message(
        f"{festival}: {action}",
        "\n".join(lines),
        first.recipient.email,
        title=title,
        subtitle=subtitle,
        url=link,
        button="Открыть анкету",
        template=f"emails/{event_type}.html",
        data={
            "festival": festival,
            "participant": participant,
            "participant_email": app.owner.email,
            "organizer_name": actors,
            "actor_unknown": event.actor_id is None,
            "status": status.label,
            "active": status == Application.Status.ACTIVE,
            "event_date": event_date,
            "changed_fields": changed_fields,
        },
        notification_type=event.get_event_type_display(),
        headers={"Message-ID": f"<notification-{dispatch_id}@ri-fest.local>"}
        if dispatch_id is not None
        else None,
    )
