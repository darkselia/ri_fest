from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Q

from accounts.models import VKIdentity

from .channels import configured_channels
from .models import (
    ACTIVATION_EVENTS,
    ACTIVE_APPLICATION_EVENTS,
    NotificationDelivery,
    NotificationEvent,
    NotificationSubscription,
    PersonalEvent,
)


def notification_delay():
    return timedelta(seconds=settings.NOTIFICATION_UPDATE_DELAY_SECONDS)


def delivery_ready_at(delivery):
    if delivery.event.event_type == PersonalEvent.FORM_CHANGED or (
        delivery.channel == "email" and delivery.event.event_type in ACTIVATION_EVENTS
    ):
        return delivery.event.created_at + notification_delay()
    return None


def candidate_ids(festival):
    if not festival.team_id or not configured_channels():
        return []
    return list(
        get_user_model()
        .objects.filter(is_active=True, is_staff=True)
        .filter(Q(groups=festival.team.group) | Q(is_superuser=True))
        .distinct()
        .values_list("pk", flat=True)
    )


def record_event(application, actor, event_type, recipients, *, changes=None):
    event = NotificationEvent.objects.create(
        application=application,
        actor=actor,
        event_type=event_type,
        changes=changes or [],
    )
    quiet_withdrawal = (
        event_type == NotificationEvent.Type.WITHDRAWN
        and _cancel_recent_activation_email(event)
    )
    if not application.festival.team_id:
        return event
    recipients = [
        user
        for user in recipients
        if user.pk != actor.pk and user.is_active and user.is_staff
    ]
    recipient_ids = [user.pk for user in recipients]
    member_ids = set(
        get_user_model()
        .objects.filter(pk__in=recipient_ids, groups=application.festival.team.group_id)
        .values_list("pk", flat=True)
    )
    subscriptions = {}
    for user_id, channel in NotificationSubscription.objects.filter(
        user_id__in=recipient_ids,
        team_id=application.festival.team_id,
        event_type=event_type,
    ).values_list("user_id", "channel"):
        subscriptions.setdefault(user_id, set()).add(channel)
    deliveries = []
    configured = configured_channels()
    vk_identities = dict(
        VKIdentity.objects.filter(user_id__in=recipient_ids).values_list(
            "user_id", "pk"
        )
    )
    for user in recipients:
        if not user.is_superuser and user.pk not in member_ids:
            continue
        channels = {
            code: channel
            for code, channel in configured.items()
            if (user.pk in vk_identities if code == "vk" else channel.available(user))
        }
        if quiet_withdrawal:
            channels.pop("email", None)
        selected = subscriptions.get(user.pk, set()) & channels.keys()
        deliveries.extend(
            NotificationDelivery(
                event=event,
                recipient=user,
                channel=channel,
                vk_identity_id=vk_identities[user.pk] if channel == "vk" else None,
            )
            for channel in selected
        )
    NotificationDelivery.objects.bulk_create(deliveries)
    return event


def _skip_pending_emails(deliveries, reason):
    deliveries.filter(channel="email", status="pending").update(
        status="skipped", last_error=reason
    )


def cancel_draft_emails(application_ids):
    _skip_pending_emails(
        NotificationDelivery.objects.filter(
            event__application_id__in=application_ids,
            event__event_type__in=ACTIVE_APPLICATION_EVENTS,
        ),
        "Анкета возвращена в черновик.",
    )


def _cancel_recent_activation_email(withdrawal):
    activation = (
        NotificationEvent.objects.filter(
            application_id=withdrawal.application_id,
            event_type__in=ACTIVATION_EVENTS,
            pk__lt=withdrawal.pk,
        )
        .order_by("-pk")
        .first()
    )
    delay = notification_delay()
    if activation is None or withdrawal.created_at - activation.created_at >= delay:
        return False
    emails = NotificationDelivery.objects.filter(
        event__application_id=withdrawal.application_id,
        event_id__gte=activation.pk,
        event_id__lt=withdrawal.pk,
        event__event_type__in=ACTIVE_APPLICATION_EVENTS,
        channel="email",
    )
    _skip_pending_emails(emails, "Анкета отозвана в период ожидания уведомления.")
    return not emails.filter(Q(status="sent") | Q(attempts__gt=0)).exists()
