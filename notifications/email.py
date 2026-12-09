from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage
from django.db import transaction
from django.urls import reverse

from applications.models import Application
from festivals.models import Festival

from .channels import available_channels
from .models import NotificationDelivery, NotificationSubscription


def user_name(user):
    return (
        f"{user.get_full_name().strip()} ({user.email})"
        if user.get_full_name().strip()
        else user.email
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
        event = delivery.event
        action = event.get_event_type_display()
        link = settings.SITE_URL + reverse(
            "admin:applications_application_change", args=[application.pk]
        )
        actor = user_name(event.actor) if event.actor else "Удалённый пользователь"
        lines = [
            f"{action} в фестивале «{festival.name}».",
            f"Анкета: {application.display_name} (ID {application.pk})",
            f"Владелец: {user_name(application.owner)}",
            f"Действие выполнил: {actor}",
        ]
        if event.event_type == event.Type.UPDATED:
            lines.append("Изменённые ответы:")
            lines.extend(f"{item['field']}: {item['value']}" for item in event.changes)
            if not event.changes:
                lines.append("Сведения об изменениях недоступны.")
        lines.extend(["", f"Посмотреть на сайте: {link}"])
        delivery.attempts += 1
        try:
            sent = EmailMessage(
                f"{festival.name}: {action}",
                "\n".join(lines),
                settings.DEFAULT_FROM_EMAIL,
                [user.email],
            ).send()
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
