from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from applications.services import save_application
from notifications.models import (
    NotificationDelivery,
    NotificationEvent,
    NotificationSubscription,
)
from notifications.outbox import process_notification_outbox

pytestmark = [pytest.mark.django_db, pytest.mark.postgres]


@pytest.fixture(autouse=True)
def no_wait_for_mail_rendering_tests(settings):
    settings.NOTIFICATION_UPDATE_DELAY_SECONDS = 0


def test_superuser_without_membership_receives_subscribed_team(cabinet, settings):
    settings.SITE_URL = "http://localhost:8081"
    settings.MAILERS = {
        "default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}
    }
    owner, _, festival, field, price, option = cabinet
    admin = get_user_model().objects.create_superuser(
        "admin@example.invalid", "password", email_verified_at=timezone.now()
    )
    assert not admin.groups.exists()
    NotificationSubscription.objects.create(
        user=admin, team=festival.team, event_type="first_submission", channel="email"
    )
    data = {f"field_{field.pk}": "Участник", f"field_{price.pk}": [str(option.pk)]}
    app, _ = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    delivery = NotificationDelivery.objects.get(event__application=app, recipient=admin)
    process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "sent"
    assert mail.outbox[0].to == [admin.email]


def test_email_changes_and_revoked_subscription(cabinet, settings, client):
    settings.SITE_URL = "http://localhost:8081"
    settings.MAILERS = {
        "default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}
    }
    owner, _, festival, field, price, option = cabinet
    recipient = get_user_model().objects.create_user(
        "recipient@example.invalid",
        "password",
        is_staff=True,
        email_verified_at=timezone.now(),
    )
    recipient.groups.add(festival.team.group)
    subscription = NotificationSubscription.objects.create(
        user=recipient,
        team=festival.team,
        event_type=NotificationEvent.Type.UPDATED,
        channel="email",
    )
    data = {f"field_{field.pk}": "Старый ответ", f"field_{price.pk}": [str(option.pk)]}
    app, form = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    assert form.is_valid()
    data[f"field_{field.pk}"] = "Новый ответ"
    save_application(actor=owner, application_id=app.pk, data=data)
    delivery = NotificationDelivery.objects.get(event__event_type="updated")
    process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "sent"
    assert len(mail.outbox) == 1
    assert f"Изменено: {field.label}" in mail.outbox[0].body
    assert "Старый ответ" not in mail.outbox[0].body
    assert "Новый ответ" not in mail.outbox[0].body
    assert mail.outbox[0].alternatives[0].mimetype == "text/html"
    assert "Позднее изменение" not in mail.outbox[0].body
    assert owner.email in mail.outbox[0].body
    assert f"/admin/applications/application/{app.pk}/change/" in mail.outbox[0].body
    client.force_login(recipient)
    assert (
        client.get(f"/admin/applications/application/{app.pk}/change/").status_code
        == 200
    )
    process_notification_outbox()
    assert len(mail.outbox) == 1
    data[f"field_{field.pk}"] = "Позднее изменение"
    save_application(actor=owner, application_id=app.pk, data=data)
    subscription.delete()
    other = NotificationDelivery.objects.exclude(pk=delivery.pk).get()
    process_notification_outbox()
    other.refresh_from_db()
    assert other.status == "skipped"
    assert len(mail.outbox) == 1


def test_mailpit_receives_notification(cabinet, settings):
    import json
    from urllib.parse import urlencode
    from urllib.request import urlopen
    from uuid import uuid4

    settings.SITE_URL = settings.SITE_URL or "http://localhost:8081"
    settings.MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {"host": "mailpit", "port": 1025, "timeout": 5},
        }
    }
    owner, _, festival, field, price, option = cabinet
    address = f"notification-{uuid4().hex}@example.invalid"
    recipient = get_user_model().objects.create_user(
        address, "password", is_staff=True, email_verified_at=timezone.now()
    )
    recipient.groups.add(festival.team.group)
    NotificationSubscription.objects.create(
        user=recipient,
        team=festival.team,
        event_type="first_submission",
        channel="email",
    )
    data = {
        f"field_{field.pk}": "Тестовый участник",
        f"field_{price.pk}": [str(option.pk)],
    }
    app, _ = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    delivery = NotificationDelivery.objects.get(event__application=app)
    process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "sent"
    with urlopen(
        "http://mailpit:8025/api/v1/search?" + urlencode({"query": f"to:{address}"}),
        timeout=5,
    ) as response:
        results = json.load(response)
    message = next(
        item for item in results["messages"] if festival.name in item["Subject"]
    )
    with urlopen(
        f"http://mailpit:8025/api/v1/message/{message['ID']}", timeout=5
    ) as response:
        payload = json.load(response)
    assert payload["To"][0]["Address"] == address
    assert owner.email in payload["Text"]
    assert f"/admin/applications/application/{app.pk}/change/" in payload["Text"]
    assert (
        f"{settings.SITE_URL}/admin/applications/application/{app.pk}/change/"
        in payload["Text"]
    )


def test_smtp_failure_is_saved_without_sensitive_details(
    cabinet, settings, monkeypatch, client
):
    from django.core.mail import EmailMessage

    settings.SITE_URL = "http://localhost:8081"
    owner, _, festival, field, price, option = cabinet
    recipient = get_user_model().objects.create_user(
        "recipient@example.invalid",
        "password",
        is_staff=True,
        email_verified_at=timezone.now(),
    )
    recipient.groups.add(festival.team.group)
    NotificationSubscription.objects.create(
        user=recipient,
        team=festival.team,
        event_type="first_submission",
        channel="email",
    )
    data = {f"field_{field.pk}": "Участник", f"field_{price.pk}": [str(option.pk)]}
    app, _ = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    delivery = NotificationDelivery.objects.get(event__application=app)

    def fail(*args, **kwargs):
        raise OSError("secret SMTP password")

    monkeypatch.setattr(EmailMessage, "send", fail)
    process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "pending" and delivery.attempts == 1
    assert "secret" not in delivery.last_error
    app.refresh_from_db()
    assert app.status == "active"
    client.force_login(recipient)
    response = client.get("/account/notifications/")
    assert "Электронная почта" in response.content.decode()
    assert response.context["has_selection"]
    assert NotificationSubscription.objects.filter(
        user=recipient,
        team=festival.team,
        event_type="first_submission",
        channel="email",
    ).exists()


@pytest.mark.django_db(transaction=True)
def test_manual_command_and_worker_do_not_duplicate(cabinet, settings):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections

    settings.SITE_URL = "http://localhost:8081"
    settings.MAILERS = {
        "default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}
    }
    owner, _, festival, field, price, option = cabinet
    recipient = get_user_model().objects.create_user(
        "parallel@example.invalid",
        "password",
        is_staff=True,
        email_verified_at=timezone.now(),
    )
    recipient.groups.add(festival.team.group)
    NotificationSubscription.objects.create(
        user=recipient,
        team=festival.team,
        event_type="first_submission",
        channel="email",
    )
    app, _ = save_application(
        actor=owner,
        festival_id=festival.pk,
        data={f"field_{field.pk}": "Участник", f"field_{price.pk}": [str(option.pk)]},
        submit=True,
    )
    delivery = NotificationDelivery.objects.get(event__application=app)
    barrier = Barrier(2)

    def send(process):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            process()
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(send, process_notification_outbox),
            pool.submit(
                send,
                lambda: call_command("process_notification_outbox", stdout=StringIO()),
            ),
        ]
        for future in futures:
            future.result(timeout=20)
    delivery.refresh_from_db()
    assert delivery.status == "sent" and delivery.attempts == 1
    assert len(mail.outbox) == 1
