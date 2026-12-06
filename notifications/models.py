from django.conf import settings
from django.db import models


class OrganizerNotificationPreference(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    channels_configured = models.BooleanField(default=False)
    muted_teams = models.ManyToManyField("festivals.OrganizerTeam", blank=True)


class OrganizerNotificationChannel(models.Model):
    preference = models.ForeignKey(
        OrganizerNotificationPreference,
        on_delete=models.CASCADE,
        related_name="channels",
    )
    channel = models.CharField(max_length=16)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["preference", "channel"], name="unique_notification_channel"
            )
        ]
