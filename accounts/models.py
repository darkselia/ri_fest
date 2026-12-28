from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from .managers import UserManager

PRIVACY_CONSENT_VERSION = "2"


class User(AbstractUser):
    username = None
    email = models.EmailField("email", unique=True)
    privacy_consent_at = models.DateTimeField(
        "Согласие на обработку персональных данных получено", null=True, editable=False
    )
    privacy_consent_version = models.CharField(
        "Версия согласия на обработку персональных данных",
        max_length=20,
        blank=True,
        editable=False,
    )
    email_verification_pending = models.BooleanField(
        "Ожидает подтверждения email", default=False, editable=False
    )
    email_verified_at = models.DateTimeField(
        "Email подтверждён", null=True, blank=True, editable=False
    )
    pending_email = models.EmailField(
        "Новый email ожидает подтверждения", blank=True, default="", editable=False
    )
    email_change_id = models.UUIDField(null=True, blank=True, editable=False)
    hide_archived_festivals = models.BooleanField(default=False, editable=False)
    hidden_teams = models.ManyToManyField(
        "festivals.OrganizerTeam", blank=True, related_name="hidden_by", editable=False
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = "пользователь"
        verbose_name_plural = "пользователи"
        constraints = [
            models.UniqueConstraint(
                Lower("email"), name="accounts_user_email_ci_unique"
            ),
        ]

    def save(self, *args, **kwargs):
        self.email = type(self).objects.normalize_email(self.email)
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.email


class VKIdentity(models.Model):
    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="vk_identity"
    )
    vk_user_id = models.PositiveBigIntegerField(unique=True)


class VKAttempt(models.Model):
    token = models.CharField(max_length=64, unique=True)
    session_key = models.CharField(max_length=40)
    purpose = models.CharField(max_length=16)
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE)
    vk_user_id = models.PositiveBigIntegerField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    code = models.CharField(max_length=8)

    @property
    def available(self):
        return self.consumed_at is None and self.expires_at > timezone.now()
