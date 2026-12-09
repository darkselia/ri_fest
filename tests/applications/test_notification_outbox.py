from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.utils import timezone

from applications.services import save_application
from notifications.models import (
    NotificationDelivery,
    NotificationEvent,
    NotificationSubscription,
)
from notifications.outbox import process_notification_outbox

pytestmark = [pytest.mark.django_db, pytest.mark.postgres]


def setup_recipient(cabinet, settings, address="outbox@example.invalid"):
    settings.SITE_URL = "http://localhost:8081"
    settings.NOTIFICATION_UPDATE_DELAY_SECONDS = 1800
    settings.MAILERS = {
        "default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}
    }
    owner, _, festival, field, price, option = cabinet
    recipient = get_user_model().objects.create_user(
        address,
        "password",
        is_staff=True,
        email_verified_at=timezone.now(),
    )
    recipient.groups.add(festival.team.group)
    for event_type in ("first_submission", "updated"):
        NotificationSubscription.objects.create(
            user=recipient, team=festival.team, event_type=event_type, channel="email"
        )
    data = {f"field_{field.pk}": "Начало", f"field_{price.pk}": [str(option.pk)]}
    app, _ = save_application(
        actor=owner, festival_id=festival.pk, data=data, submit=True
    )
    return owner, field, data, app


def test_updates_wait_for_last_edit_and_send_latest_value(cabinet, settings):
    owner, field, data, app = setup_recipient(cabinet, settings)
    process_notification_outbox()
    assert len(mail.outbox) == 1
    for value in ("Первое", "Последнее"):
        data[f"field_{field.pk}"] = value
        save_application(actor=owner, application_id=app.pk, data=data)
    events = list(
        NotificationEvent.objects.filter(
            application=app, event_type="updated"
        ).order_by("pk")
    )
    now = timezone.now()
    NotificationEvent.objects.filter(pk=events[0].pk).update(
        created_at=now - timedelta(minutes=40)
    )
    NotificationEvent.objects.filter(pk=events[1].pk).update(
        created_at=now - timedelta(minutes=20)
    )
    process_notification_outbox()
    assert len(mail.outbox) == 1
    NotificationEvent.objects.filter(pk=events[1].pk).update(
        created_at=now - timedelta(minutes=31)
    )
    process_notification_outbox()
    assert len(mail.outbox) == 2
    assert "Последнее" in mail.outbox[1].body
    assert "Первое" not in mail.outbox[1].body
    assert list(
        NotificationDelivery.objects.filter(event__in=events).values_list(
            "status", flat=True
        )
    ) == ["sent", "sent"]


def test_retry_after_smtp_failure(cabinet, settings, monkeypatch):
    from django.core.mail import EmailMessage

    setup_recipient(cabinet, settings)
    original = EmailMessage.send

    def fail(*args, **kwargs):
        raise OSError("secret")

    monkeypatch.setattr(EmailMessage, "send", fail)
    process_notification_outbox()
    delivery = NotificationDelivery.objects.get(event__event_type="first_submission")
    delivery.refresh_from_db()
    assert delivery.status == "pending" and delivery.attempts == 1
    assert "secret" not in delivery.last_error
    delivery.dispatch.next_attempt_at = timezone.now() - timedelta(seconds=1)
    delivery.dispatch.save(update_fields=["next_attempt_at"])
    monkeypatch.setattr(EmailMessage, "send", original)
    process_notification_outbox()
    delivery.refresh_from_db()
    assert delivery.status == "sent" and delivery.attempts == 2
    assert len(mail.outbox) == 1


def test_revoked_subscription_skips_pending_delivery(cabinet, settings):
    setup_recipient(cabinet, settings)
    NotificationSubscription.objects.filter(event_type="first_submission").delete()
    process_notification_outbox()
    delivery = NotificationDelivery.objects.get(event__event_type="first_submission")
    assert delivery.status == "skipped"
    assert not getattr(mail, "outbox", [])


def test_combined_updates_reach_mailpit(cabinet, settings):
    import json
    from urllib.parse import urlencode
    from urllib.request import urlopen
    from uuid import uuid4

    address = f"outbox-{uuid4().hex}@example.invalid"
    owner, field, data, app = setup_recipient(cabinet, settings, address)
    settings.MAILERS = {
        "default": {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {"host": "mailpit", "port": 1025, "timeout": 5},
        }
    }
    settings.NOTIFICATION_UPDATE_DELAY_SECONDS = 1
    for value in ("Старое значение", "Новое значение"):
        data[f"field_{field.pk}"] = value
        save_application(actor=owner, application_id=app.pk, data=data)
    events = list(
        NotificationEvent.objects.filter(
            application=app, event_type="updated"
        ).order_by("pk")
    )
    start = timezone.now() - timedelta(seconds=3)
    for index, event in enumerate(events):
        NotificationEvent.objects.filter(pk=event.pk).update(
            created_at=start + timedelta(microseconds=index)
        )
    process_notification_outbox()
    with urlopen(
        "http://mailpit:8025/api/v1/search?" + urlencode({"query": f"to:{address}"}),
        timeout=5,
    ) as response:
        messages = json.load(response)["messages"]
    summaries = [
        message for message in messages if "Изменения анкеты" in message["Subject"]
    ]
    assert len(summaries) == 1
    with urlopen(
        f"http://mailpit:8025/api/v1/message/{summaries[0]['ID']}", timeout=5
    ) as response:
        body = json.load(response)["Text"]
    assert "Новое значение" in body
    assert "Старое значение" not in body


@pytest.mark.django_db(transaction=True)
def test_parallel_processors_send_once(cabinet, settings):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections

    setup_recipient(cabinet, settings)
    barrier = Barrier(2)

    def process():
        close_old_connections()
        barrier.wait(timeout=10)
        process_notification_outbox()
        close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(process) for _ in range(2)]
        for future in futures:
            future.result(timeout=20)
    assert len(mail.outbox) == 1
    assert (
        NotificationDelivery.objects.get(event__event_type="first_submission").status
        == "sent"
    )


@pytest.mark.django_db(transaction=True)
def test_slow_smtp_does_not_block_application_edit(cabinet, settings, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.core.mail import EmailMessage
    from django.db import close_old_connections

    owner, field, data, app = setup_recipient(cabinet, settings)
    started, release = Event(), Event()
    original = EmailMessage.send

    def slow_send(message, *args, **kwargs):
        started.set()
        assert release.wait(timeout=15)
        return original(message, *args, **kwargs)

    def process():
        close_old_connections()
        try:
            process_notification_outbox()
        finally:
            close_old_connections()

    def edit():
        close_old_connections()
        try:
            data[f"field_{field.pk}"] = "Во время отправки"
            return save_application(actor=owner, application_id=app.pk, data=data)
        finally:
            close_old_connections()

    monkeypatch.setattr(EmailMessage, "send", slow_send)
    with ThreadPoolExecutor(max_workers=2) as pool:
        sending = pool.submit(process)
        try:
            assert started.wait(timeout=10)
            _, form = pool.submit(edit).result(timeout=5)
            assert form.is_valid()
        finally:
            release.set()
        sending.result(timeout=15)
