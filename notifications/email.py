from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from applications.models import Application
from content.email import email_message
from festivals.models import Festival

from .channels import available_channels
from .models import NotificationDelivery, NotificationEvent, NotificationSubscription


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
    event_date = timezone.localtime(deliveries[-1].event.created_at).strftime(
        "%d.%m.%Y, %H:%M"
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
        lines.append(f"Статус: {app.get_status_display()}")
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
            "status": app.get_status_display(),
            "active": app.status == Application.Status.ACTIVE,
            "event_date": event_date,
            "changed_fields": changed_fields,
        },
        notification_type=event.get_event_type_display(),
        headers={"Message-ID": f"<notification-{dispatch_id}@ri-fest.local>"}
        if dispatch_id is not None
        else None,
    )


def send_email_delivery(delivery_id):
    delivery = NotificationDelivery.objects.select_related("event__application").get(
        pk=delivery_id
    )
    application_id = delivery.event.application_id
    festival_id = delivery.event.application.festival_id
    with transaction.atomic():
        festival = Festival.objects.select_for_update().get(pk=festival_id)
        user = (
            get_user_model().objects.select_for_update().get(pk=delivery.recipient_id)
        )
        application = Application.objects.select_for_update().get(pk=application_id)
        delivery = NotificationDelivery.objects.select_for_update().get(pk=delivery_id)
        if (
            delivery.channel != "email"
            or delivery.status != "pending"
            or delivery.dispatch_id
        ):
            return delivery.status
        allowed = (
            festival.team_id is not None
            and user.is_active
            and user.is_staff
            and user.email_verified_at
            and user.pk != delivery.event.actor_id
            and application.owner_id is not None
            and application.status != Application.Status.DRAFT
            and (
                user.is_superuser
                or user.groups.filter(pk=festival.team.group_id).exists()
            )
            and "email" in available_channels(user)
            and NotificationSubscription.objects.filter(
                user=user,
                team_id=festival.team_id,
                event_type=delivery.event.event_type,
                channel="email",
            ).exists()
            and user.has_perm("applications.view_application")
        )
        if not allowed:
            delivery.status = "skipped"
            delivery.last_error = "Получатель или подписка недоступны."
            delivery.save(update_fields=["status", "last_error"])
            return delivery.status
        delivery.attempts += 1
        try:
            sent = build_email([delivery]).send()
            if not sent:
                raise RuntimeError("No messages sent")
        except Exception as error:
            delivery.status = "failed"
            delivery.last_error = f"Ошибка отправки ({type(error).__name__})."
        else:
            delivery.status = "sent"
            delivery.last_error = ""
        delivery.save(update_fields=["status", "attempts", "last_error"])
        return delivery.status
