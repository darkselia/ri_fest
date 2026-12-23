from django.conf import settings
from django.db import models


class PersonalEvent(models.TextChoices):
    FESTIVAL_SOON = "festival_soon", "Фестиваль скоро начнётся"
    FORM_CHANGED = "form_changed", "Форма анкеты изменилась"


class NotificationEvent(models.Model):
    class Type(models.TextChoices):
        FIRST_SUBMISSION = "first_submission", "Первая отправка анкеты"
        REPEATED_SUBMISSION = "repeated_submission", "Повторная отправка анкеты"
        UPDATED = "updated", "Изменение анкеты"
        WITHDRAWN = "withdrawn", "Отзыв анкеты"
        RESTORED = "restored", "Восстановление участия"

    application = models.ForeignKey(
        "applications.Application", on_delete=models.CASCADE
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL
    )
    event_type = models.CharField(
        max_length=32, choices=Type.choices + PersonalEvent.choices
    )
    dedupe_key = models.CharField(max_length=100, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    changes = models.JSONField(default=list, blank=True)

    class Meta:
        verbose_name = "событие уведомления"
        verbose_name_plural = "события уведомлений"


ACTIVATION_EVENTS = (
    NotificationEvent.Type.FIRST_SUBMISSION,
    NotificationEvent.Type.REPEATED_SUBMISSION,
    NotificationEvent.Type.RESTORED,
)
ACTIVE_APPLICATION_EVENTS = (*ACTIVATION_EVENTS, NotificationEvent.Type.UPDATED)


class NotificationSubscription(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    team = models.ForeignKey(
        "festivals.OrganizerTeam", on_delete=models.CASCADE, null=True, blank=True
    )
    event_type = models.CharField(max_length=32, choices=NotificationEvent.Type.choices)
    channel = models.CharField(max_length=16)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "team", "event_type", "channel"],
                name="unique_notification_subscription",
            ),
            models.UniqueConstraint(
                fields=["user", "event_type", "channel"],
                condition=models.Q(team__isnull=True),
                name="unique_personal_notification_subscription",
            ),
        ]


class NotificationDispatch(models.Model):
    next_attempt_at = models.DateTimeField()
    status = models.CharField(max_length=16, default="pending")
    attempts = models.PositiveIntegerField(default=0)


class NotificationDelivery(models.Model):
    event = models.ForeignKey(
        NotificationEvent, on_delete=models.CASCADE, related_name="deliveries"
    )
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    channel = models.CharField(max_length=16)
    status = models.CharField(max_length=16, default="pending")
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    vk_identity_id = models.PositiveBigIntegerField(null=True, blank=True)
    dispatch = models.ForeignKey(
        NotificationDispatch,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="deliveries",
    )

    class Meta:
        verbose_name = "доставка уведомления"
        verbose_name_plural = "доставки уведомлений"
        constraints = [
            models.UniqueConstraint(
                fields=["event", "recipient", "channel"],
                name="unique_notification_delivery",
            )
        ]
