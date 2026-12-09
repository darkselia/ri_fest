import logging
import smtplib
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from applications.models import Application

from .channels import available_channels, configured_channels
from .email import user_name
from .models import (
    NotificationDelivery,
    NotificationDispatch,
    NotificationEvent,
    NotificationSubscription,
)

logger = logging.getLogger(__name__)


def prepare_dispatches(now, limit=100):
    candidates = list(
        NotificationDelivery.objects.filter(status="pending", dispatch__isnull=True)
        .order_by("event__created_at", "pk")
        .values_list("pk", "event__application_id")
    )
    created = 0
    for delivery_id, application_id in candidates:
        if created >= limit:
            break
        with transaction.atomic():
            app = (
                Application.objects.select_for_update(skip_locked=True)
                .filter(pk=application_id)
                .first()
            )
            if not app:
                continue
            first = (
                NotificationDelivery.objects.select_related("event")
                .filter(pk=delivery_id, status="pending", dispatch__isnull=True)
                .first()
            )
            if not first:
                continue
            deliveries = [first]
            if (
                first.channel == "email"
                and first.event.event_type == NotificationEvent.Type.UPDATED
            ):
                delay = timedelta(seconds=settings.NOTIFICATION_UPDATE_DELAY_SECONDS)
                others = (
                    NotificationDelivery.objects.filter(
                        status="pending",
                        dispatch__isnull=True,
                        event__application_id=application_id,
                        event__event_type=NotificationEvent.Type.UPDATED,
                        recipient_id=first.recipient_id,
                        channel=first.channel,
                    )
                    .select_related("event")
                    .order_by("event__created_at", "pk")
                )
                deliveries = []
                last = None
                for delivery in others:
                    if last is not None and delivery.event.created_at - last >= delay:
                        break
                    deliveries.append(delivery)
                    last = delivery.event.created_at
                if last + delay > now:
                    continue
            dispatch = NotificationDispatch.objects.create(next_attempt_at=now)
            NotificationDelivery.objects.filter(
                pk__in=[d.pk for d in deliveries]
            ).update(dispatch=dispatch)
            created += 1
    return created


def allowed(delivery):
    event = delivery.event
    app = event.application
    festival = app.festival
    user = delivery.recipient
    return bool(
        festival.team_id
        and user.is_active
        and user.is_staff
        and user.email_verified_at
        and user.pk != event.actor_id
        and app.owner_id
        and app.status != Application.Status.DRAFT
        and (
            user.is_superuser or user.groups.filter(pk=festival.team.group_id).exists()
        )
        and delivery.channel in available_channels(user)
        and user.has_perm("applications.view_application")
        and NotificationSubscription.objects.filter(
            user=user,
            team_id=festival.team_id,
            event_type=event.event_type,
            channel=delivery.channel,
        ).exists()
    )


def build_email(dispatch, deliveries):
    first = deliveries[0]
    event = first.event
    app = event.application
    festival = app.festival
    is_update = event.event_type == NotificationEvent.Type.UPDATED
    action = "Изменения анкеты" if is_update else event.get_event_type_display()
    lines = [
        f"{action} в фестивале «{festival.name}».",
        f"Анкета: {app.display_name} (ID {app.pk})",
        f"Владелец: {user_name(app.owner)}",
    ]
    actors = list(
        dict.fromkeys(
            user_name(d.event.actor) if d.event.actor else "Удалённый пользователь"
            for d in deliveries
        )
    )
    lines.append("Действие выполнили: " + ", ".join(actors))
    if is_update:
        lines.append("Изменённые ответы:")
        values = {}
        for delivery in deliveries:
            for index, item in enumerate(delivery.event.changes):
                key = (
                    ("field", item["field_id"])
                    if "field_id" in item
                    else ("legacy", delivery.pk, index)
                )
                values[key] = f"{item['field']}: {item['value']}"
        lines.extend(list(values.values()) or ["Сведения об изменениях недоступны."])
    lines.extend(
        [
            "",
            "Посмотреть на сайте: "
            + settings.SITE_URL
            + reverse("admin:applications_application_change", args=[app.pk]),
        ]
    )
    return EmailMessage(
        f"{festival.name}: {action}",
        "\n".join(lines),
        settings.DEFAULT_FROM_EMAIL,
        [first.recipient.email],
        headers={"Message-ID": f"<notification-{dispatch.pk}@ri-fest.local>"},
    )


def process_dispatch(dispatch_id, now):
    with transaction.atomic():
        dispatch = (
            NotificationDispatch.objects.select_for_update(skip_locked=True)
            .filter(pk=dispatch_id, status="pending", next_attempt_at__lte=now)
            .first()
        )
        if not dispatch:
            return
        deliveries = list(
            dispatch.deliveries.select_related(
                "recipient",
                "event__actor",
                "event__application__owner",
                "event__application__festival__team",
            )
            .filter(status="pending")
            .order_by("event__created_at", "pk")
        )
        eligible = []
        for delivery in deliveries:
            if allowed(delivery):
                eligible.append(delivery)
            else:
                delivery.status = "skipped"
                delivery.last_error = "Получатель или подписка недоступны."
                delivery.save(update_fields=["status", "last_error"])
        if not eligible:
            dispatch.status = "skipped"
            dispatch.save(update_fields=["status"])
            return
        dispatch.attempts += 1
        try:
            channel = configured_channels()[eligible[0].channel]
            if not channel.send_dispatch(dispatch, eligible):
                raise RuntimeError("No messages sent")
        except Exception as error:
            permanent = (
                isinstance(error, smtplib.SMTPResponseException)
                and 500 <= error.smtp_code < 600
            )
            dispatch.status = (
                "failed" if permanent or dispatch.attempts >= 3 else "pending"
            )
            if dispatch.status == "pending":
                dispatch.next_attempt_at = timezone.now() + timedelta(
                    minutes=(2 if dispatch.attempts == 1 else 10)
                )
            message = f"Ошибка отправки ({type(error).__name__})."
        else:
            dispatch.status = "sent"
            message = ""
        dispatch.save(update_fields=["status", "attempts", "next_attempt_at"])
        dispatch.deliveries.filter(pk__in=[d.pk for d in eligible]).update(
            status=dispatch.status, attempts=dispatch.attempts, last_error=message
        )


def process_notification_outbox(limit=100):
    now = timezone.now()
    prepare_dispatches(now, limit)
    ids = list(
        NotificationDispatch.objects.filter(status="pending", next_attempt_at__lte=now)
        .order_by("next_attempt_at", "pk")
        .values_list("pk", flat=True)[:limit]
    )
    for dispatch_id in ids:
        process_dispatch(dispatch_id, now)
    logger.info("Обработано уведомлений: %s", len(ids))
    return len(ids)
