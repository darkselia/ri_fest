import logging
import smtplib
from collections import Counter
from datetime import timedelta

from django.db import DatabaseError, transaction
from django.utils import timezone

from accounts.models import VKIdentity
from applications.models import Application

from .channels import available_channels, configured_channels
from .models import (
    ACTIVATION_EVENTS,
    NotificationDelivery,
    NotificationDispatch,
    NotificationEvent,
    NotificationSubscription,
    PersonalEvent,
)
from .services import delivery_ready_at, notification_delay

logger = logging.getLogger(__name__)


def prepare_dispatches(now, limit=100):
    delay = notification_delay()
    candidates = (
        NotificationDelivery.objects.filter(status="pending", dispatch__isnull=True)
        .exclude(
            channel="email",
            event__event_type__in=ACTIVATION_EVENTS,
            event__created_at__gt=now - delay,
        )
        .exclude(
            event__event_type=PersonalEvent.FORM_CHANGED,
            event__application__festival__status="draft",
        )
        .exclude(
            event__event_type=PersonalEvent.FORM_CHANGED,
            event__created_at__gt=now - delay,
        )
        .order_by("event__created_at", "pk")
        .values_list(
            "pk",
            "event__application_id",
            "event__event_type",
            "recipient_id",
            "channel",
        )
    )
    created = 0
    deferred = set()
    for (
        delivery_id,
        application_id,
        event_type,
        recipient_id,
        channel,
    ) in candidates.iterator(chunk_size=256):
        if created >= limit:
            break
        group = (application_id, recipient_id, channel)
        is_update = channel == "email" and event_type == NotificationEvent.Type.UPDATED
        if is_update and group in deferred:
            continue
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
                for delivery in others.iterator(chunk_size=256):
                    if last is not None and delivery.event.created_at - last >= delay:
                        break
                    deliveries.append(delivery)
                    last = delivery.event.created_at
                if last + delay > now:
                    deferred.add(group)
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
    if event.event_type in PersonalEvent.values:
        from .personal import personal_delivery_allowed

        return (
            delivery.channel in available_channels(user)
            and (
                delivery.channel != "vk"
                or VKIdentity.objects.filter(
                    pk=delivery.vk_identity_id, user=user
                ).exists()
            )
            and personal_delivery_allowed(delivery)
        )
    return bool(
        festival.team_id
        and user.is_active
        and user.is_staff
        and (delivery.channel != "email" or user.email_verified_at)
        and (
            delivery.channel != "vk"
            or VKIdentity.objects.filter(
                pk=delivery.vk_identity_id,
                user=user,
            ).exists()
        )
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


def _permanent_send_error(error):
    from .vk import VKRequestError

    if isinstance(error, VKRequestError):
        return error.category == "vk" and error.code in (5, 7, 15, 900, 901, 902)
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return bool(error.recipients) and all(
            500 <= code < 600 for code, _ in error.recipients.values()
        )
    if isinstance(error, smtplib.SMTPResponseException):
        return 500 <= error.smtp_code < 600
    return isinstance(error, smtplib.SMTPNotSupportedError)


def process_dispatch(dispatch_id, now):
    with transaction.atomic():
        dispatch = (
            NotificationDispatch.objects.select_for_update(skip_locked=True)
            .filter(pk=dispatch_id, status="pending", next_attempt_at__lte=now)
            .first()
        )
        if not dispatch:
            waiting = NotificationDispatch.objects.filter(
                pk=dispatch_id, status="pending", next_attempt_at__lte=now
            ).exists()
            return "locked" if waiting else "changed"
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
        # A dispatch prepared before the waiting rule was enabled can still be pending.
        if deliveries:
            ready_at = delivery_ready_at(deliveries[0])
            if ready_at is not None and ready_at > now:
                dispatch.next_attempt_at = ready_at
                dispatch.save(update_fields=["next_attempt_at"])
                return "deferred"
        eligible = []
        for delivery in deliveries:
            if allowed(delivery):
                eligible.append(delivery)
            else:
                NotificationDelivery.objects.filter(
                    pk=delivery.pk, status="pending"
                ).update(
                    status="skipped", last_error="Получатель или подписка недоступны."
                )
        # Reload immediately before building the message; SMTP cannot be atomic with access changes.
        deliveries = list(
            NotificationDelivery.objects.filter(
                pk__in=[delivery.pk for delivery in eligible], status="pending"
            )
            .select_related(
                "recipient",
                "event__actor",
                "event__application__owner",
                "event__application__festival__team",
            )
            .order_by("event__created_at", "pk")
        )
        eligible = []
        for delivery in deliveries:
            if allowed(delivery):
                eligible.append(delivery)
            else:
                NotificationDelivery.objects.filter(
                    pk=delivery.pk, status="pending"
                ).update(
                    status="skipped", last_error="Получатель или подписка недоступны."
                )
        if not eligible:
            dispatch.status = "skipped"
            dispatch.save(update_fields=["status"])
            return "skipped"
        dispatch.attempts += 1
        try:
            channel = configured_channels()[eligible[0].channel]
            if not channel.send_dispatch(dispatch, eligible):
                raise RuntimeError("No messages sent")
        except DatabaseError:
            # Beat will revisit an uncommitted dispatch instead of counting a DB error as an SMTP attempt.
            raise
        except Exception as error:
            dispatch.status = (
                "failed"
                if _permanent_send_error(error) or dispatch.attempts >= 3
                else "pending"
            )
            if dispatch.status == "pending":
                dispatch.next_attempt_at = timezone.now() + timedelta(
                    minutes=(2 if dispatch.attempts == 1 else 10)
                )
            message = f"Ошибка отправки ({type(error).__name__})."
            if isinstance(error, OSError) and not isinstance(
                error,
                (
                    smtplib.SMTPResponseException,
                    smtplib.SMTPRecipientsRefused,
                    smtplib.SMTPNotSupportedError,
                ),
            ):
                message = f"Результат отправки неизвестен ({type(error).__name__})."
        else:
            dispatch.status = "sent"
            message = ""
        dispatch.save(update_fields=["status", "attempts", "next_attempt_at"])
        dispatch.deliveries.filter(pk__in=[d.pk for d in eligible]).update(
            status=dispatch.status, attempts=dispatch.attempts, last_error=message
        )
        return "retry" if dispatch.status == "pending" else dispatch.status


def process_notification_outbox(limit=100):
    now = timezone.now()
    prepare_dispatches(now, limit)
    ids = list(
        NotificationDispatch.objects.filter(status="pending", next_attempt_at__lte=now)
        .order_by("next_attempt_at", "pk")
        .values_list("pk", flat=True)[:limit]
    )
    outcomes = Counter(process_dispatch(dispatch_id, now) for dispatch_id in ids)
    oldest = (
        NotificationDelivery.objects.filter(status="pending")
        .order_by("event__created_at")
        .values_list("event__created_at", flat=True)
        .first()
    )
    oldest_seconds = max(0, int((now - oldest).total_seconds())) if oldest else 0
    logger.info(
        "Очередь уведомлений: sent=%s skipped=%s failed=%s retry=%s deferred=%s locked=%s changed=%s oldest_seconds=%s",
        outcomes["sent"],
        outcomes["skipped"],
        outcomes["failed"],
        outcomes["retry"],
        outcomes["deferred"],
        outcomes["locked"],
        outcomes["changed"],
        oldest_seconds,
    )
    return len(ids)
