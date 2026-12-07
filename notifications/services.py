from django.contrib.auth import get_user_model

from .channels import available_channels
from .models import NotificationDelivery, NotificationEvent, NotificationSubscription


def candidate_ids(festival):
    if not festival.team_id or not available_registry():
        return []
    return list(
        get_user_model()
        .objects.filter(is_active=True, is_staff=True, groups=festival.team.group)
        .values_list("pk", flat=True)
    )


def available_registry():
    from django.conf import settings

    from .channels import CHANNELS

    return set(CHANNELS) & set(settings.NOTIFICATION_ENABLED_CHANNELS)


def record_event(application, actor, event_type, recipients):
    event = NotificationEvent.objects.create(
        application=application, actor=actor, event_type=event_type
    )
    if not application.festival.team_id:
        return event
    for user in recipients:
        if user.pk == actor.pk or not user.is_active or not user.is_staff:
            continue
        if not user.groups.filter(pk=application.festival.team.group_id).exists():
            continue
        channels = available_channels(user)
        selected = NotificationSubscription.objects.filter(
            user=user,
            team_id=application.festival.team_id,
            event_type=event_type,
            channel__in=channels,
        ).values_list("channel", flat=True)
        NotificationDelivery.objects.bulk_create(
            [
                NotificationDelivery(event=event, recipient=user, channel=channel)
                for channel in selected
            ]
        )
    return event
