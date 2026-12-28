from datetime import timedelta
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from accounts.models import VKIdentity
from applications.models import Application
from applications.services import can_submit_application, saved_answer_errors
from festivals.access import visible_festivals
from festivals.models import Festival

from .channels import available_channels
from .models import (
    NotificationDelivery,
    NotificationEvent,
    NotificationSubscription,
    PersonalEvent,
)


def _enqueue(application, event_type, *, actor=None, key=None, details=None):
    user = application.owner
    channels = set(
        NotificationSubscription.objects.filter(
            user=user,
            team__isnull=True,
            event_type=event_type,
            channel__in=available_channels(user),
        ).values_list("channel", flat=True)
    )
    if (
        not channels
        or not user.is_active
        or not visible_festivals(user).filter(pk=application.festival_id).exists()
    ):
        return
    defaults = {
        "application": application,
        "event_type": event_type,
        "actor": actor,
        "changes": details or [],
    }
    if key is None:
        event = NotificationEvent.objects.create(**defaults)
    else:
        event, created = NotificationEvent.objects.get_or_create(
            dedupe_key=key, defaults=defaults
        )
        if not created:
            return
    vk_id = (
        VKIdentity.objects.filter(user=user).values_list("pk", flat=True).first()
        if "vk" in channels
        else None
    )
    NotificationDelivery.objects.bulk_create(
        [
            NotificationDelivery(
                event=event,
                recipient=user,
                channel=channel,
                vk_identity_id=vk_id if channel == "vk" else None,
            )
            for channel in channels
        ]
    )


def schema_subscriber_errors(festival, rows, *, template=None):
    subscribers = NotificationSubscription.objects.filter(
        team__isnull=True, event_type=PersonalEvent.FORM_CHANGED
    ).values("user_id")
    applications = (
        Application.objects.filter(
            festival=festival,
            owner_id__in=subscribers,
            owner__is_active=True,
            was_submitted=True,
            status__in=(
                Application.Status.ACTIVE,
                Application.Status.DRAFT,
                Application.Status.ARCHIVED,
            ),
        )
        .select_related("owner", "festival")
        .prefetch_related("answers", "service_selections__option", "fee_locks")
    )
    template = template or festival.application_templates.first()
    applications = applications.filter(template=template)
    return [
        (app, saved_answer_errors(app, festival=festival, schema_rows=rows))
        for app in applications
    ]


def queue_schema_changes(previous_errors, festival, actor, rows):
    for app, old_errors in previous_errors:
        errors = saved_answer_errors(app, festival=festival, schema_rows=rows)
        skipped = NotificationDelivery.objects.filter(
            event__application=app,
            event__event_type=PersonalEvent.FORM_CHANGED,
            status="pending",
        ).update(status="skipped", last_error="Форма анкеты обновлена повторно.")
        if errors and (skipped or errors - old_errors):
            _enqueue(app, PersonalEvent.FORM_CHANGED, actor=actor)


def queue_festival_reminders(now=None):
    now = now or timezone.now()
    # Include adjacent UTC dates for festivals in a different time zone.
    candidates = Festival.objects.filter(
        status=Festival.Status.OPEN,
        start_date__range=(now.date(), now.date() + timedelta(days=8)),
    ).values_list("pk", flat=True)
    for festival_id in candidates.iterator():
        with transaction.atomic():
            festival = (
                Festival.objects.select_for_update().filter(pk=festival_id).first()
            )
            if festival is None:
                continue
            local_now = timezone.localtime(now, ZoneInfo(festival.timezone))
            if (
                festival.status != Festival.Status.OPEN
                or not festival.start_date
                or local_now.hour < 10
            ):
                continue
            days = (festival.start_date - local_now.date()).days
            if days not in (1, 7):
                continue
            subscribed = NotificationSubscription.objects.filter(
                team__isnull=True,
                event_type=PersonalEvent.FESTIVAL_SOON,
            ).values("user_id")
            applications = (
                Application.objects.filter(
                    festival=festival,
                    status=Application.Status.ACTIVE,
                    owner_id__in=subscribed,
                    owner__is_active=True,
                )
                .select_related("owner", "festival")
                .order_by("owner_id", "pk")
            )
            seen = set()
            for app in applications.iterator():
                if app.owner_id in seen:
                    continue
                seen.add(app.owner_id)
                _enqueue(
                    app,
                    PersonalEvent.FESTIVAL_SOON,
                    key=f"reminder:{festival.pk}:{app.owner_id}:{festival.start_date}:{days}",
                    details={
                        "start_date": festival.start_date.isoformat(),
                        "days": days,
                    },
                )


def personal_delivery_allowed(delivery, now=None):
    event = delivery.event
    app = event.application
    festival = app.festival
    user = delivery.recipient
    if (
        not user.is_active
        or app.owner_id != user.pk
        or festival.status not in (Festival.Status.OPEN, Festival.Status.RUNNING)
        or not visible_festivals(user).filter(pk=festival.pk).exists()
        or not NotificationSubscription.objects.filter(
            user=user,
            team__isnull=True,
            event_type=event.event_type,
            channel=delivery.channel,
        ).exists()
    ):
        return False
    if event.event_type == PersonalEvent.FORM_CHANGED:
        editable = app.status == Application.Status.ACTIVE or (
            app.status == Application.Status.DRAFT and app.was_submitted
        )
        return (
            editable
            and can_submit_application(festival)
            and bool(saved_answer_errors(app))
        )
    if (
        not festival.start_date
        or festival.start_date.isoformat() != event.changes["start_date"]
    ):
        return False
    local_today = timezone.localtime(
        now or timezone.now(), ZoneInfo(festival.timezone)
    ).date()
    return (festival.start_date - local_today).days == event.changes[
        "days"
    ] and Application.objects.filter(
        festival=festival,
        owner=user,
        status=Application.Status.ACTIVE,
    ).exists()
